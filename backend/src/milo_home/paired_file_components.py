"""The shared private file scope and its exact same-generation restore projection."""

from dataclasses import dataclass

from .database import Database
from .native_session_backup import independent_output
from .paired_activity_files import archived_recovery_files, recovery_file_index
from .paired_attachment_backup import (
    attachment_index,
    bounded_index,
    capture_attachments,
    restore_attachments,
    verify_attachment_archive,
    verify_attachment_source,
)
from .public_asset_backup import (
    capture_public_assets,
    public_asset_index,
    verify_public_archive,
    verify_public_source,
)


def check_asset_roots(stores, home, workspace, output):
    for store in stores:
        if store is not None:
            store.check_workspace(workspace)
            independent_output(store.root, output)
            independent_output(store.root, home)
    if all(store is not None for store in stores):
        independent_output(stores[0].root, stores[1].root)


@dataclass
class FileComponents:
    private_store: object
    public_store: object
    budget: int
    activities: bool
    private: list
    pending: list
    public: list

    @classmethod
    def source(cls, database, private_store, public_store, budget, *, activities):
        private, pending = source_file_index(database, private_store, budget, activities=activities)
        public = public_asset_index(database, budget)
        if private and private_store is None:
            raise ValueError("Paired capture requires the indexed attachment store")
        if public and public_store is None:
            raise ValueError("Paired capture requires the indexed public asset store")
        return cls(private_store, public_store, budget, activities, private, pending, public)

    @property
    def peak_bytes(self):
        return 4 * sum(item["size_bytes"] for item in [*self.private, *self.public])

    def verify_index(self, database):
        current = source_file_index(
            database, self.private_store, self.budget, activities=self.activities
        )
        if (
            current != (self.private, self.pending)
            or public_asset_index(database, self.budget) != self.public
        ):
            raise ValueError("Paired source has a different private or public file index")

    def capture(self, output):
        capture_attachments(output, self.private_store, self.private)
        capture_public_assets(output, self.public_store, self.public)

    def verify_source(self):
        verify_attachment_source(self.private_store, self.private)
        verify_public_source(self.public_store, self.public)

    def add_manifest(self, manifest):
        manifest["public_assets"] = {
            "source": str(self.public_store.root) if self.public_store else None,
            "index": self.public,
        }
        if self.activities:
            manifest["activity_recovery_files"] = self.pending
        if self.private:
            manifest["attachment_source"] = str(self.private_store.root)
        verify_attachment_archive(manifest, self.private)
        verify_public_archive(manifest, self.public)


def source_file_index(database, store, budget, *, activities):
    indexed = attachment_index(database, budget, activities=activities)
    pending = recovery_file_index(database, store, budget) if activities else []
    return bounded_index([*indexed, *pending], budget), pending


def archive_file_index(database, manifest, budget):
    indexed = attachment_index(database, budget, activities=manifest["version"] == 5)
    pending = archived_recovery_files(database, manifest, budget)
    return bounded_index([*indexed, *pending], budget)


def restore_private_files(archive, output, manifest, budget):
    index = archive_file_index(Database(output / "business.sqlite3"), manifest, budget)
    restored = restore_attachments(archive, output, index, budget)
    return {
        "attachments_restored": restored,
        "activity_files_restored": sum("attempt_id" in item for item in index),
        "activity_recovery_files_restored": len(manifest.get("activity_recovery_files", [])),
    }

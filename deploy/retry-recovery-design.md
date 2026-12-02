# Execution retry and recovery design

Implemented on 2026-12-02 with additive business schema 42. Activation requires
an explicit network policy on the existing native binding. An upgrade alone
does not change transport behavior or grant recovery authority.

## Problem

The previous runtime explicitly disabled request and stream retries. Its recurring
reply, work, and activity consumers can persistently fault their entire entry
after one failed execution. Startup reservation backoff does not recover a
network failure after execution begins. The existing explicit reply continuation
also rejects an original delivery that already has a failed terminal event.

Enabling a retry count alone leaves failure classification, recovery eligibility,
entry health, configuration identity, and operator visibility unresolved.

## Required behavior

| Evidence | Behavior |
| --- | --- |
| Transient request or stream failure within an active turn | Bounded native retries within the original turn and deadline |
| Temporary rate limiting | Honor server advice; define a finite fallback when advice is absent |
| Authentication, quota, billing, or configuration rejection | Stop the affected capability with a specific explanation |
| Valid output already sealed | Retry only the original save or publication |
| Acceptance, terminal state, or process stop is unknown | Retain occupancy and reconcile original evidence |
| Known failed terminal, confirmed stop, no successful output | Consider a separately authorized, bounded continuation |
| Confirmed failure isolated to one batch | Preserve its history without permanently disabling unrelated ready work |

HTTP status alone cannot prove that earlier tools had no effects. Business input
identity, turn identity, publication idempotency, and external side effects have
different guarantees. Arbitrary shell or remote writes must not be replayed on
the assumption that an input ID makes them idempotent.

## Implementation

1. Add shared structured failure evidence and classification for the three
   consumers, retaining the original private journal as the authority.
2. Register a versioned transport policy against the original business binding.
   Apply only validated runtime overrides; retain the original profile bytes,
   configuration fingerprint, native thread, model policy, and workspace.
3. Bound both HTTP and sampling retries, explicitly disable unbounded connection
   retries, and preserve cancellation, budget, billing, and deadline checks.
   Nested retry counts multiply and must be tested as a combined policy.
4. Separate batch failures, temporary dependency cooldown, and persistent
   administrative blocks. Persist cooldown and permit a single eligible
   half-open claim under the existing shared lock. Empty queues do not create
   paid health probes.
5. Extend reply recovery for validated failed-terminal deliveries without
   retransmitting visitor bodies. Preserve the original mapping and failed run,
   grant at most one successor per original batch initially, and charge any new
   turn to the existing shared launch budget. Unknown effects require explicit
   reconciliation or supervised continuation. Work and activity recovery retain
   their own file, input, and publication semantics.
6. Expose retry timing, exhaustion, pending publication, and reconciliation in
   API and UI state. Distinguish configuration readiness from admission to the
   automatic service. Never claim later messages are unaffected when the
   service or shared native conversation is blocked.

## Compatibility and release gates

Use additive migrations and include all policy, health, and recovery records in
doctor checks and paired backup/restore. Preserve original counters and immutable
execution evidence. Restarting must not grant another recovery permission.

Publish readers that understand new recovery evidence before writing it. Once a
failed-terminal continuation exists, an older reader that rejects that evidence
is not a safe rollback target. Roll back policy activation while retaining a
compatible reader; never overwrite newer messages with an older database.

Release validation includes the installed native executable against a synthetic
HTTP provider: 504 recovery, 429 with and without Retry-After, stream interruption
around tool execution, retry exhaustion, unique continuation across crashes,
publication without another generation, shared cooldown, cancellation, budget
limits, and paired restoration. UI changes also require type checking, production
build, and desktop/mobile browser checks.

The existing request-only setting does not retry every 429 in the assessed
version. Observed 429 behavior also differs with server retry advice. These cases
must remain distinct from quota exhaustion and must not be covered by a blanket
retry of every failed turn.

## Bounded policy and failure isolation

The initial policy uses request retries **2**, stream retries **1**, and
`features.unbounded_connection_retries=false`. In installed Codex 0.172.0,
continuous synthetic 504 failures produce at most **6 HTTP attempts per sampling
request**, within one native turn. A turn can have several tool/sampling steps;
6 is not a whole-turn request budget. The original whole-turn deadline still
applies. CLI overrides leave the original config bytes and fingerprint intact.

Typed native error facts classify transient transport, rate limiting,
authentication, quota, configuration, invalid output, cancellation, and unknown
failure. Provider error prose, endpoints and credentials are not copied into
public failure observations. Known stopped local failures do not latch the
whole recurring entry; unknown acceptance/terminal/stop keeps reconciliation
and occupancy. Authentication/quota/configuration requires explicit repair.

Dependency identity hashes the original binding, normalized profile and effective
model. Entries using the same identity share health; distinct profiles retain
their own health. After three consecutive transient/rate-limit failures, new
claims wait 60, 120, 240, then at most 300 seconds. A real eligible job under the
existing global lock performs the half-open check. Success clears counters;
failure history survives. Empty queues never trigger paid probes.

One failed ordinary reply may receive one successor after 30 seconds. Automatic
continuation requires accepted, acknowledged, failed-terminal and stopped facts,
no final result, and only known safe read/message item types. Command execution,
file changes, MCP and unknown item types require supervised continuation. The
new turn resumes the original thread, omits visitor bodies and charges the usual
launch budget. The original failed run remains intact. A successor reservation
is committed with the business run before the private claim; a crash retains
that reservation and cannot grant a second delivery. A failed successor exhausts
this automatic permission. Work/activity failures never requeue arbitrary effects.

Sealed reply results receive at most three publication-only retries: one on the
next check, then after 30 and 60 seconds. They create no native turn. Exhaustion keeps
the sealed output and occupancy for explicit `reply-service replay`. Activity
and work retain their original result-only recovery commands; unresolved
publication or effects must be reconciled before resuming those services.

## Operator commands

Use the original deployment config, owner and native home. These examples contain
placeholders and do not install or enable timers:

```bash
milo-home --config /path/to/site.toml init-db
milo-home --config /path/to/site.toml network-policy configure \
  --owner OWNER_UUID --native-home /path/to/original-native-home \
  --expected-revision 0 --request-retries 2 --stream-retries 1 --automatic-replies
milo-home --config /path/to/site.toml network-policy show \
  --owner OWNER_UUID --native-home /path/to/original-native-home
```

Configuration revisions are immutable. Later changes use the revision reported
by `show`. The command reports actual dependency counters and administrative
blocks; it does not call a model. After repairing authentication/configuration,
`network-policy reset-health --owner ... --native-home ... --profile ...` clears
only that profile's health under the shared lock. Resume the affected service
separately after reconciling its original execution. Neither operation deletes
failure facts or grants another successor.

An operator who has reviewed earlier effects can explicitly continue a known
failed reply using `reply-service continue --owner ... --run ... --native-home ...
--confirm-stop --execute`, with the original profile and protected credential
file supplied as usual. This is a new charged turn. Repeating the command returns
the same recorded successor. A sealed result instead requires `reply-service
replay`; it must never use continuation.

API observations expose failure category/time, cooldown time and per-conversation
recovery counts. Service observations expire independently. Preparation `ready`
and `automatic_ready` are separate; a valid profile does not mean the service is
enabled or allowed to claim. Synthetic response fragments are in
`examples/execution-recovery.json`.

## Verified installed-executable boundaries

Against loopback synthetic HTTP with the actual App Server 0.172.0: two 504s then
success completed one turn with three requests; continuous 504 stopped at six;
429 without advice stopped at one, and Retry-After:1 produced two requests about
one second apart. A stream cutoff before a tool recovered in the same turn.
A completed append tool followed by a stream cutoff recovered with one append.
A cutoff while receiving a tool result failed after one append: this has effects
and is deliberately excluded from automatic continuation. Interrupting server
backoff stopped with one request. These are synthetic evidence, not a guarantee
of exactly-once execution for arbitrary external tools.

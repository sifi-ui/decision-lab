---------------------------- MODULE Session ----------------------------
(***************************************************************************)
(* The life of one dlab work directory (golden paths G1 and G2).          *)
(*                                                                         *)
(* status   - the "status" field of .state.json (dlab.session.TRANSITIONS) *)
(* log      - number of entries in _opencode_logs/main.log                 *)
(* runs     - number of opencode runs started in this directory            *)
(*                                                                         *)
(* A run starts from "created"; it ends completed, failed or interrupted.  *)
(* A failed or interrupted session may be resumed (--continue-dir), which  *)
(* validates the directory first and only appends to the log.             *)
(* ResumeClobbers models the old bug: resume deleted/overwrote state and   *)
(* logs before validating, and accepted a completed directory.            *)
(***************************************************************************)
EXTENDS Naturals

CONSTANTS MaxRuns, ResumeClobbers

VARIABLES status, log, runs

vars == <<status, log, runs>>

Statuses == {"created", "running", "completed", "failed", "interrupted"}
Resumable == {"failed", "interrupted"}
Settled == {"completed", "failed", "interrupted"}

TypeOK == /\ status \in Statuses
          /\ log \in Nat
          /\ runs \in 0..MaxRuns

Init == /\ status = "created"
        /\ log = 0
        /\ runs = 0

\* Setup after creation failed (image build, container start).
SetupFail == /\ status = "created"
             /\ status' = "failed"
             /\ UNCHANGED <<log, runs>>

\* opencode starts; its first log line is appended.
Start == /\ status = "created"
         /\ runs < MaxRuns
         /\ status' = "running"
         /\ runs' = runs + 1
         /\ log' = log + 1

Complete == /\ status = "running"
            /\ status' = "completed"
            /\ log' = log + 1
            /\ UNCHANGED runs

Fail == /\ status = "running"
        /\ status' = "failed"
        /\ log' = log + 1
        /\ UNCHANGED runs

\* Ctrl+C / SIGTERM (during setup or the run), or a crashed run found on
\* resume with a dead pid.
Interrupt == /\ status \in {"created", "running"}
             /\ status' = "interrupted"
             /\ UNCHANGED <<log, runs>>

\* Correct resume: validate first, keep state, append to the log.
Resume == /\ status \in Resumable
          /\ runs < MaxRuns
          /\ status' = "running"
          /\ runs' = runs + 1
          /\ log' = log + 1

\* Broken resume: wipes and rewrites main.log before validating anything,
\* and does not refuse a completed directory.
ClobberResume == /\ ResumeClobbers
                 /\ status \in Resumable \cup {"completed"}
                 /\ runs < MaxRuns
                 /\ status' = "running"
                 /\ runs' = runs + 1
                 /\ log' = 1

\* Nothing left to do: a settled session stays as it is.
Done == /\ status \in Settled
        /\ UNCHANGED vars

Next == SetupFail \/ Start \/ Complete \/ Fail \/ Interrupt
        \/ Resume \/ ClobberResume \/ Done

Spec == /\ Init /\ [][Next]_vars
        /\ WF_vars(Start \/ SetupFail \/ Interrupt)
        /\ WF_vars(Complete \/ Fail \/ Interrupt)

(* Safety: resuming never shrinks the log and never reopens a completed *)
(* session.                                                             *)
ResumeNeverDestroysState ==
    [][/\ log' >= log
       /\ (status = "completed" => status' = "completed")]_vars

(* Liveness: every session eventually settles (runs are bounded). *)
EventuallySettled == <>[](status \in Settled)
=============================================================================

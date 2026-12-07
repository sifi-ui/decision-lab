---------------------------- MODULE Parallel ----------------------------
(***************************************************************************)
(* The parallel-agents tool (dlab/js/parallel-agents.ts).                  *)
(*                                                                         *)
(* N instances of one agent run at once. Each instance moves through       *)
(*   pending -> running -> succeeded | failed | timed_out                  *)
(* and, under the `retry` policy, running -> retrying -> running while it  *)
(* has retries left (failures and timeouts are both retried). A failed or  *)
(* timed-out instance under `fail_fast` cancels every other unsettled      *)
(* instance (it becomes failed). Setup or spawn errors fail an instance    *)
(* before it runs. A running process either exits within T ticks or hangs; *)
(* only the per-attempt timeout (timeout_minutes, which kills the process  *)
(* tree) moves a hung process on. The consolidator runs once, after every  *)
(* instance settled, and only when at least MinSucceeded succeeded.        *)
(*                                                                         *)
(* Time is a tick counter. Everything except a running process is          *)
(* instantaneous: no tick happens while an instance is pending, retrying,  *)
(* due for cancellation, or due for its timeout.                           *)
(*                                                                         *)
(* EveryInstanceSettles is stated as bounded liveness (every instance has  *)
(* settled once the clock passes the worst-case deadline), which is a      *)
(* state invariant. The unbounded form EveryInstanceEventuallySettles is   *)
(* also checked as a temporal property in Parallel.cfg. The bounded form   *)
(* is the one the broken model must violate because golden/tlc.py only     *)
(* recognises invariant and action-property violation messages by name.    *)
(*                                                                         *)
(* The per-instance status alphabet and transitions are the table          *)
(* `instance_states` in dlab/data/parallel_agent.schema.json; the          *)
(* conformance test checks this spec reaches exactly those transitions.    *)
(* The statuses are model values (printed unquoted in TLC's state dump),   *)
(* which keeps the dumped `status` tuple readable by golden/tlc.py.        *)
(***************************************************************************)
EXTENDS Naturals, FiniteSets

CONSTANTS
    pending, running, retrying, succeeded, failed, timed_out,
                  \* the instance statuses (model values named as in the code)
    N,            \* number of instances (prompts)
    MaxRetries,   \* schema field max_retries
    MinSucceeded, \* schema field consolidate_min_succeeded
    T,            \* ticks per attempt (timeout_minutes)
    HasTimeout    \* TRUE: every attempt is bounded by the timeout

ASSUME N \in Nat \ {0} /\ MaxRetries \in Nat /\ MinSucceeded \in Nat \ {0} /\ T \in Nat \ {0}
ASSUME HasTimeout \in BOOLEAN

Instances == 1..N
Policies  == {"continue", "fail_fast", "retry"}
Terminal  == {succeeded, failed, timed_out}
States    == {pending, running, retrying} \cup Terminal
\* Worst case: every instance uses all its attempts and each runs into the timeout.
Deadline  == (MaxRetries + 1) * T

VARIABLES
    policy,       \* failure_behavior, fixed for the run
    status,       \* status[i]: the state persisted in state.json
    attempts,     \* attempts started per instance
    hung,         \* the current attempt's process will never exit by itself
    elapsed,      \* ticks the current attempt has been running
    clock,        \* global ticks since the run started
    consolidated  \* the consolidator was started

vars == <<policy, status, attempts, hung, elapsed, clock, consolidated>>

Succeeded  == {i \in Instances : status[i] = succeeded}
Tripped    == policy = "fail_fast" /\ \E i \in Instances : status[i] \in {failed, timed_out}
AllSettled == \A i \in Instances : status[i] \in Terminal

TypeOK ==
    /\ policy \in Policies
    /\ status \in [Instances -> States]
    /\ attempts \in [Instances -> 0..(MaxRetries + 1)]
    /\ hung \in [Instances -> BOOLEAN]
    /\ elapsed \in [Instances -> 0..T]
    /\ clock \in 0..(Deadline + 1)
    /\ consolidated \in BOOLEAN

Init ==
    /\ policy \in Policies
    /\ status = [i \in Instances |-> pending]
    /\ attempts = [i \in Instances |-> 0]
    /\ hung = [i \in Instances |-> FALSE]
    /\ elapsed = [i \in Instances |-> 0]
    /\ clock = 0
    /\ consolidated = FALSE

\* Copying the work dir or spawning opencode throws: the instance fails without running.
SetupFail(i) ==
    /\ status[i] = pending
    /\ status' = [status EXCEPT ![i] = failed]
    /\ UNCHANGED <<policy, attempts, hung, elapsed, clock, consolidated>>

Spawn(i) ==
    /\ status[i] = pending
    /\ ~Tripped
    /\ status' = [status EXCEPT ![i] = running]
    /\ attempts' = [attempts EXCEPT ![i] = 1]
    /\ elapsed' = [elapsed EXCEPT ![i] = 0]
    /\ UNCHANGED <<policy, hung, clock, consolidated>>

CanRetry(i) == policy = "retry" /\ attempts[i] <= MaxRetries

\* The attempt ends with outcome `bad` (failed or timed_out).
EndBadly(i, bad) ==
    /\ status' = [status EXCEPT ![i] = IF CanRetry(i) THEN retrying ELSE bad]
    /\ UNCHANGED <<policy, attempts, hung, elapsed, clock, consolidated>>

\* The process exits by itself (exit code 0 or not).
Exit(i) ==
    /\ status[i] = running
    /\ ~hung[i]
    /\ \/ /\ status' = [status EXCEPT ![i] = succeeded]
          /\ UNCHANGED <<policy, attempts, hung, elapsed, clock, consolidated>>
       \/ EndBadly(i, failed)

Hang(i) ==
    /\ status[i] = running
    /\ ~hung[i]
    /\ elapsed[i] < T
    /\ hung' = [hung EXCEPT ![i] = TRUE]
    /\ UNCHANGED <<policy, status, attempts, elapsed, clock, consolidated>>

TimeoutDue(i) == HasTimeout /\ status[i] = running /\ elapsed[i] = T

\* The per-attempt timer fires and kills the process tree.
Timeout(i) ==
    /\ TimeoutDue(i)
    /\ EndBadly(i, timed_out)

Retry(i) ==
    /\ status[i] = retrying
    /\ status' = [status EXCEPT ![i] = running]
    /\ attempts' = [attempts EXCEPT ![i] = @ + 1]
    /\ hung' = [hung EXCEPT ![i] = FALSE]
    /\ elapsed' = [elapsed EXCEPT ![i] = 0]
    /\ UNCHANGED <<policy, clock, consolidated>>

\* fail_fast: after the first failure every unsettled instance is stopped.
Cancel(i) ==
    /\ Tripped
    /\ status[i] \in {pending, running}
    /\ status' = [status EXCEPT ![i] = failed]
    /\ UNCHANGED <<policy, attempts, hung, elapsed, clock, consolidated>>

\* Time passes. A process that has not hung exits within T ticks.
Due(i) ==
    \/ status[i] \in {pending, retrying}
    \/ Tripped /\ status[i] = running
    \/ TimeoutDue(i)
    \/ status[i] = running /\ ~hung[i] /\ elapsed[i] = T
Tick ==
    /\ clock <= Deadline
    /\ \A i \in Instances : ~Due(i)
    /\ clock' = clock + 1
    /\ elapsed' = [i \in Instances |-> IF status[i] = running /\ elapsed[i] < T
                                         THEN elapsed[i] + 1 ELSE elapsed[i]]
    /\ UNCHANGED <<policy, status, attempts, hung, consolidated>>

Consolidate ==
    /\ AllSettled
    /\ ~consolidated
    /\ Cardinality(Succeeded) >= MinSucceeded
    /\ consolidated' = TRUE
    /\ UNCHANGED <<policy, status, attempts, hung, elapsed, clock>>

\* Waiting: a hung process keeps the run waiting; a finished run stays finished.
StillHung(i) == status[i] = running /\ hung[i] /\ UNCHANGED vars
Finished == AllSettled /\ UNCHANGED vars

Next ==
    \/ \E i \in Instances :
         SetupFail(i) \/ Spawn(i) \/ Exit(i) \/ Hang(i) \/ Timeout(i) \/ Retry(i) \/ Cancel(i)
         \/ StillHung(i)
    \/ Tick
    \/ Consolidate
    \/ Finished

Fairness ==
    /\ \A i \in Instances :
         /\ WF_vars(Spawn(i)) /\ WF_vars(Exit(i)) /\ WF_vars(Timeout(i))
         /\ WF_vars(Retry(i)) /\ WF_vars(Cancel(i))
    /\ WF_vars(Tick)
    /\ WF_vars(Consolidate)

Spec == Init /\ [][Next]_vars /\ Fairness

----------------------------------------------------------------------------
\* Safety

\* Bounded liveness: once the worst-case deadline has passed, every instance has settled.
EveryInstanceSettles == clock > Deadline => AllSettled
ConsolidateOnlyWithQuorum == consolidated => Cardinality(Succeeded) >= MinSucceeded
ConsolidateOnlyWhenSettled == consolidated => AllSettled
RetriesBounded == \A i \in Instances : attempts[i] <= IF policy = "retry" THEN MaxRetries + 1 ELSE 1
RetryOnlyUnderRetryPolicy == \A i \in Instances : status[i] = retrying => policy = "retry"
\* A settled instance never changes again.
SettledIsFinal == [][\A i \in Instances : status[i] \in Terminal => status'[i] = status[i]]_vars

\* Liveness

EveryInstanceEventuallySettles == <>(\A i \in Instances : status[i] \in Terminal)
ConsolidatorRunsWhenAllowed == [](AllSettled /\ Cardinality(Succeeded) >= MinSucceeded => <>consolidated)
=============================================================================

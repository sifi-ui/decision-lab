----------------------------- MODULE Benchmark -----------------------------
(***************************************************************************)
(* FuturePath Lab hill-climb (decision-packs/futurepath/docker/            *)
(* futurepath_lib/lab.py, function hillclimb).                             *)
(*                                                                         *)
(* Each proposal (add or remove one probe) is scored on the dev split and  *)
(* on the holdout split, then accepted or rejected. lab.accepts() keeps a  *)
(* proposal only if the dev score improves strictly AND the holdout score  *)
(* is not lower. The climb stops when a proposal does not improve dev, or  *)
(* when the step budget is spent.                                          *)
(*                                                                         *)
(* Scores are abstracted to integers 0..MaxScore (lab.py: floats in        *)
(* [0, 1]). A score is the credit from ids the framework knows plus, if    *)
(* CountUnknown, credit from unknown pillar/link ids. lab.py validates ids *)
(* up front and counts only known ids, so the correct config sets          *)
(* CountUnknown = FALSE; the broken config sets it TRUE and ScoreBounded   *)
(* fails, which is the bug the validation removed.                         *)
(*                                                                         *)
(* phase is the variable lab.py records (TRANSITIONS, log "phases").      *)
(***************************************************************************)
EXTENDS Naturals

CONSTANTS MaxScore, MaxSteps, MaxUnknown, CountUnknown

VARIABLES phase,   \* "start" | "proposed" | "scored" | "accepted" | "rejected" | "done"
          dev,     \* dev score of the current (accepted) framework
          hold,    \* holdout score of the current framework
          cdev,    \* dev score of the proposal
          chold,   \* holdout score of the proposal
          steps    \* accepted moves so far

vars == <<phase, dev, hold, cdev, chold, steps>>

Scores == 0..MaxScore

\* Score of one evaluation: known credit, plus unknown-id credit if it is (wrongly) counted.
Score(known, unknown) == known + (IF CountUnknown THEN unknown ELSE 0)
Raw == {Score(k, u) : k \in Scores, u \in 0..MaxUnknown}

\* lab.accepts(): dev strictly improves and holdout does not regress.
Accepts(nd, d, nh, h) == nd > d /\ nh >= h

Init == /\ phase = "start"
        /\ dev \in Raw
        /\ hold \in Raw
        /\ cdev = 0
        /\ chold = 0
        /\ steps = 0

\* The climber proposes the next add/remove move (budget permitting).
Propose == /\ phase \in {"start", "accepted", "rejected"}
           /\ steps < MaxSteps
           /\ phase' = "proposed"
           /\ UNCHANGED <<dev, hold, cdev, chold, steps>>

\* The proposal is evaluated on both splits.
Score2 == /\ phase = "proposed"
          /\ phase' = "scored"
          /\ cdev' \in Raw
          /\ chold' \in Raw
          /\ UNCHANGED <<dev, hold, steps>>

Accept == /\ phase = "scored"
          /\ Accepts(cdev, dev, chold, hold)
          /\ phase' = "accepted"
          /\ dev' = cdev
          /\ hold' = chold
          /\ steps' = steps + 1
          /\ UNCHANGED <<cdev, chold>>

Reject == /\ phase = "scored"
          /\ ~Accepts(cdev, dev, chold, hold)
          /\ phase' = "rejected"
          /\ UNCHANGED <<dev, hold, cdev, chold, steps>>

\* No candidates at all, the last proposal did not improve dev, or the budget is spent.
Stop == /\ phase \in {"start", "accepted", "rejected"}
        /\ phase' = "done"
        /\ UNCHANGED <<dev, hold, cdev, chold, steps>>

Finished == phase = "done" /\ UNCHANGED vars

Next == Propose \/ Score2 \/ Accept \/ Reject \/ Stop \/ Finished

Spec == Init /\ [][Next]_vars

-----------------------------------------------------------------------------
\* Every score the lab computes lies within [0, MaxScore].
ScoreBounded == {dev, hold, cdev, chold} \subseteq Scores

TypeOK == /\ phase \in {"start", "proposed", "scored", "accepted", "rejected", "done"}
          /\ steps \in 0..MaxSteps

\* Accepting a proposal strictly improves dev and never lowers holdout.
AcceptMonotone == [][phase' = "accepted" => dev' > dev /\ hold' >= hold]_vars

\* The accepted dev score never decreases and the accepted holdout score never regresses.
DevNeverDecreases == [][dev' >= dev]_vars
HoldoutNeverRegresses == [][hold' >= hold]_vars
=============================================================================

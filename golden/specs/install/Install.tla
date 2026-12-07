------------------------------ MODULE Install ------------------------------
(***************************************************************************)
(* Golden path G5: `dlab install` writes a shortcut command into one       *)
(* bin-dir slot (bin_dir/<cli_name>).                                      *)
(*                                                                         *)
(* Modeled behaviour of dlab/install.py::cmd_install:                      *)
(*   rendered  config validated, names checked, wrapper text rendered      *)
(*   inspect   the slot is classified: absent, owned (a file whose second  *)
(*             line is the dlab-install-wrapper marker) or foreign         *)
(*             (anything else, including symlinks and directories)        *)
(*   commit    absent/owned -> wrapper written with fs_atomic.write_text   *)
(*             (temp file + os.replace); foreign -> refused, untouched     *)
(*                                                                         *)
(* `step` is the run's recorded history; code.TRANSITIONS equals its edge  *)
(* set. `slot` is the file on disk. A concurrent `dlab install` of the     *)
(* same name (OtherInstall) and another program or the user writing their  *)
(* own file (ForeignWrite) interleave with the run, which may crash at any *)
(* point before it finishes.                                               *)
(*                                                                         *)
(* Bridge assumption (ForeignQuiet): no foreign program writes the slot    *)
(* between the run's inspection and its os.replace, a window of one stat,  *)
(* one small read and one rename. The code cannot close it with os.replace *)
(* alone; outside that window foreign writes are unrestricted.             *)
(*                                                                         *)
(* CheckOwner = FALSE removes the ownership check (old behaviour: always   *)
(* overwrite). AtomicWrite = FALSE writes in place (truncate, then fill).  *)
(***************************************************************************)
EXTENDS TLC

CONSTANTS CheckOwner, AtomicWrite

VARIABLES slot, step, alive, writing

vars == <<slot, step, alive, writing>>

Whole == {"absent", "owned", "foreign"}
Seen  == {"absent", "owned", "foreign"}
Ended == {"installed", "refused"}

TypeOK ==
    /\ slot \in Whole \cup {"partial"}
    /\ step \in {"rendered"} \cup Seen \cup Ended
    /\ alive \in BOOLEAN
    /\ writing \in BOOLEAN

Init ==
    /\ slot \in Whole
    /\ step = "rendered"
    /\ alive = TRUE
    /\ writing = FALSE

\* The run may write over what it saw.
MayWrite(seen) == seen \in {"absent", "owned"} \/ ~CheckOwner

Inspect ==
    /\ alive
    /\ step = "rendered"
    /\ slot \in Whole
    /\ step' = slot
    /\ UNCHANGED <<slot, alive, writing>>

Commit ==
    /\ alive
    /\ step \in Seen
    /\ ~writing
    /\ IF MayWrite(step)
         THEN IF AtomicWrite
                THEN /\ slot' = "owned"
                     /\ step' = "installed"
                     /\ UNCHANGED <<alive, writing>>
                ELSE /\ slot' = "partial"
                     /\ writing' = TRUE
                     /\ UNCHANGED <<step, alive>>
         ELSE /\ step' = "refused"
              /\ UNCHANGED <<slot, alive, writing>>

\* Second half of a non-atomic write (AtomicWrite = FALSE only).
Fill ==
    /\ alive
    /\ writing
    /\ slot' = "owned"
    /\ writing' = FALSE
    /\ step' = "installed"
    /\ UNCHANGED alive

Crash ==
    /\ alive
    /\ step \notin Ended
    /\ alive' = FALSE
    /\ UNCHANGED <<slot, step, writing>>

\* Another `dlab install` of the same cli_name, as one atomic write.
OtherInstall ==
    /\ \/ slot \in {"absent", "owned"}
       \/ ~CheckOwner /\ slot = "foreign"
    /\ slot' = "owned"
    /\ UNCHANGED <<step, alive, writing>>

InWindow == alive /\ (step \in Seen \/ writing)

ForeignQuiet == ~InWindow

\* The user or another program puts its own file in the slot.
ForeignWrite ==
    /\ ForeignQuiet
    /\ slot \in {"absent", "owned"}
    /\ slot' = "foreign"
    /\ UNCHANGED <<step, alive, writing>>

Done ==
    /\ step \in Ended \/ ~alive
    /\ UNCHANGED vars

RunNext == Inspect \/ Commit \/ Fill

Next == RunNext \/ Crash \/ OtherInstall \/ ForeignWrite \/ Done

Spec == Init /\ [][Next]_vars /\ WF_vars(RunNext)

-----------------------------------------------------------------------------
\* Safety: a file dlab did not write is never replaced.
NeverClobberForeignCommand == [][slot = "foreign" => slot' = "foreign"]_vars

\* Safety: the slot always holds a complete file or nothing, even after a crash.
WholeFileOrNothing == slot \in Whole

\* Safety: a refusal leaves the foreign file in place.
RefusalLeavesForeign == step = "refused" => slot = "foreign"

\* Liveness: a run that does not crash ends installed or refused.
RunEnds == <>(step \in Ended \/ ~alive)
=============================================================================

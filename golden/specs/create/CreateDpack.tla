--------------------------- MODULE CreateDpack ---------------------------
(***************************************************************************)
(* The create/overwrite protocol of dlab.create_dpack.generate_dpack.     *)
(*                                                                         *)
(* The target directory starts absent, empty, owned (it holds the dlab     *)
(* marker .dlab-pack.json) or foreign (non-empty, no marker). The caller   *)
(* may pass overwrite_existing. The code validates its inputs, classifies  *)
(* the target, builds the whole pack in a sibling temp dir, and only then  *)
(* swaps it into place (dlab.fs_atomic.replace_dir). A build may fail at   *)
(* any point; the temp dir is then removed and the target is untouched.    *)
(*                                                                         *)
(* `phase` is what the code records in its history list (TRANSITIONS in   *)
(* dlab/create_dpack.py): idle -> validated -> building -> swapped, or     *)
(* -> aborted from any non-terminal phase.                                 *)
(*                                                                         *)
(* UnsafeOverwrite = TRUE enables the old bad action: any existing target  *)
(* is deleted first and the pack is written into it in place, with no      *)
(* ownership check. TLC must then find NeverPartialOrForeignDelete broken. *)
(***************************************************************************)
CONSTANT UnsafeOverwrite

VARIABLES phase, target, orig, temp, overwrite

vars == <<phase, target, orig, temp, overwrite>>

Kinds == {"absent", "empty", "owned", "foreign"}

\* May this run replace what is at the target path?
Allowed == \/ target \in {"absent", "empty"}
           \/ target = "owned" /\ overwrite

Init == /\ phase = "idle"
        /\ target \in Kinds
        /\ orig = target
        /\ temp = "none"
        /\ overwrite \in BOOLEAN

\* Inputs (names, model, image, text fields) pass validation.
Validate == /\ phase = "idle"
            /\ phase' = "validated"
            /\ UNCHANGED <<target, orig, temp, overwrite>>

\* Hostile or invalid input: rejected with a Fix: message, nothing written.
RejectInput == /\ phase = "idle"
               /\ phase' = "aborted"
               /\ UNCHANGED <<target, orig, temp, overwrite>>

\* Target is foreign, or owned without overwrite_existing: refused.
Refuse == /\ phase = "validated"
          /\ ~Allowed
          /\ ~UnsafeOverwrite
          /\ phase' = "aborted"
          /\ UNCHANGED <<target, orig, temp, overwrite>>

\* Correct protocol: build into a fresh sibling temp dir.
StartBuild == /\ phase = "validated"
              /\ Allowed
              /\ ~UnsafeOverwrite
              /\ phase' = "building"
              /\ temp' = "partial"
              /\ UNCHANGED <<target, orig, overwrite>>

\* Broken protocol: delete whatever is there, then write in place.
StartBuildInPlace == /\ phase = "validated"
                     /\ UnsafeOverwrite
                     /\ phase' = "building"
                     /\ target' = "partial"
                     /\ temp' = "none"
                     /\ UNCHANGED <<orig, overwrite>>

FinishBuild == /\ phase = "building"
               /\ temp = "partial"
               /\ temp' = "complete"
               /\ UNCHANGED <<phase, target, orig, overwrite>>

FinishBuildInPlace == /\ phase = "building"
                      /\ target = "partial"
                      /\ phase' = "swapped"
                      /\ target' = "owned"
                      /\ UNCHANGED <<orig, temp, overwrite>>

\* Build fails mid-way: the temp dir is removed, the target is untouched.
BuildFails == /\ phase = "building"
              /\ phase' = "aborted"
              /\ temp' = "none"
              /\ UNCHANGED <<target, orig, overwrite>>

\* os.replace the finished temp dir into place; the old owned/empty dir is removed after.
Swap == /\ phase = "building"
        /\ temp = "complete"
        /\ phase' = "swapped"
        /\ target' = "owned"
        /\ temp' = "none"
        /\ UNCHANGED <<orig, overwrite>>

Done == /\ phase \in {"swapped", "aborted"}
        /\ UNCHANGED vars

Next == \/ Validate \/ RejectInput \/ Refuse \/ StartBuild \/ StartBuildInPlace
        \/ FinishBuild \/ FinishBuildInPlace \/ BuildFails \/ Swap \/ Done

Spec == Init /\ [][Next]_vars /\ WF_vars(Next)

TypeOK == /\ phase \in {"idle", "validated", "building", "swapped", "aborted"}
          /\ target \in Kinds \cup {"partial"}
          /\ temp \in {"none", "partial", "complete"}

\* The target is never left half-written, and a foreign non-empty
\* directory is never deleted or replaced.
NeverPartialOrForeignDelete ==
    /\ target /= "partial"
    /\ orig = "foreign" => target = "foreign"

\* Every run ends, swapped or aborted.
Terminates == <>(phase \in {"swapped", "aborted"})
=============================================================================

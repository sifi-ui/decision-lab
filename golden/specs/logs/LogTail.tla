-------------------------------- MODULE LogTail --------------------------------
(***************************************************************************)
(* Incremental tailing of an append-only NDJSON log (dlab/logs.py LogTail). *)
(*                                                                         *)
(* A writer appends a planned byte stream in chunks of arbitrary size, so  *)
(* a poll can see half a line. It may also truncate the file and start     *)
(* again at the next line. A reader polls: it reads any number of the new  *)
(* bytes, keeps a partial trailing line buffered until its newline        *)
(* arrives, and delivers each complete line once. When the file shrank or  *)
(* was replaced (modelled by gen, which the code detects by inode, size   *)
(* and a head fingerprint) the reader restarts from offset 0.              *)
(*                                                                         *)
(* Each byte is <<line id, kind>>, kind "c" (content) or "nl" (newline).   *)
(* A delivered line is [id |-> line id, n |-> content bytes it carried].   *)
(*                                                                         *)
(* phase is the reader state the code stores (LogTail TRANSITIONS):       *)
(*   "empty"   no partial line buffered                                    *)
(*   "partial" a partial trailing line is buffered                         *)
(*   "reset"   truncation detected; buffer dropped, offset back to 0       *)
(*                                                                         *)
(* PARSE_PARTIAL = TRUE is the broken twin: after each read the reader     *)
(* parses the buffered partial tail as if it were a line (the old TUI bug).*)
(***************************************************************************)
EXTENDS Naturals, Sequences, FiniteSets

CONSTANTS Lines,          \* number of lines the writer plans to write
          LineLen,        \* content bytes per line (newline excluded)
          MaxChunk,       \* largest single append
          MaxTrunc,       \* how many truncations the writer may do
          PARSE_PARTIAL   \* TRUE: broken reader that parses the partial tail

VARIABLES file,       \* bytes currently in the file
          gen,        \* file identity; bumped by every truncation
          wpos,       \* bytes of Stream the writer has consumed
          trunc,      \* truncations so far
          pos,        \* reader offset into file
          rgen,       \* file identity the reader last saw
          buf,        \* reader's buffered partial line
          phase,      \* reader state (see above)
          delivered   \* lines delivered to the caller, in order

vars == <<file, gen, wpos, trunc, pos, rgen, buf, phase, delivered>>

Stride == LineLen + 1
Stream == [i \in 1..(Lines * Stride) |->
             <<(i - 1) \div Stride + 1, IF i % Stride = 0 THEN "nl" ELSE "c">>]

NextLineStart(p) == IF p % Stride = 0 THEN p ELSE (p \div Stride + 1) * Stride

Init == /\ file = <<>>
        /\ gen = 0
        /\ wpos = 0
        /\ trunc = 0
        /\ pos = 0
        /\ rgen = 0
        /\ buf = <<>>
        /\ phase = "empty"
        /\ delivered = <<>>

\* ---------------------------------------------------------------- writer
Write(n) == /\ wpos + n <= Len(Stream)
             /\ file' = file \o SubSeq(Stream, wpos + 1, wpos + n)
             /\ wpos' = wpos + n
             /\ UNCHANGED <<gen, trunc, pos, rgen, buf, phase, delivered>>

Truncate == /\ trunc < MaxTrunc
            /\ file' = <<>>
            /\ gen' = gen + 1
            /\ trunc' = trunc + 1
            /\ wpos' = NextLineStart(wpos)
            /\ UNCHANGED <<pos, rgen, buf, phase, delivered>>

\* ---------------------------------------------------------------- reader
\* Fold a chunk of bytes into (buffer, delivered lines).
RECURSIVE Feed(_, _, _)
Feed(b, d, chunk) ==
  IF chunk = <<>> THEN <<b, d>>
  ELSE LET x == Head(chunk)
       IN IF x[2] = "nl"
          THEN Feed(<<>>, Append(d, [id |-> x[1], n |-> Len(b)]), Tail(chunk))
          ELSE Feed(Append(b, x), d, Tail(chunk))

Restart == /\ (rgen # gen \/ Len(file) < pos)
           /\ pos' = 0
           /\ rgen' = gen
           /\ buf' = <<>>
           /\ phase' = "reset"
           /\ UNCHANGED <<file, gen, wpos, trunc, delivered>>

Read(k) ==
  /\ rgen = gen
  /\ pos + k <= Len(file)
  /\ LET r == Feed(buf, delivered, SubSeq(file, pos + 1, pos + k))
         tail == r[1]
         \* the broken reader parses whatever partial tail it holds
         bad == PARSE_PARTIAL /\ tail # <<>>
     IN /\ pos' = pos + k
        /\ buf' = IF bad THEN <<>> ELSE tail
        /\ delivered' = IF bad THEN Append(r[2], [id |-> tail[1][1], n |-> Len(tail)])
                        ELSE r[2]
        /\ phase' = IF buf' = <<>> THEN "empty" ELSE "partial"
  /\ UNCHANGED <<file, gen, wpos, trunc, rgen>>

\* Nothing left to do: writer finished and reader caught up.
Done == /\ wpos = Len(Stream)
        /\ rgen = gen
        /\ pos = Len(file)
        /\ UNCHANGED vars

Next == \/ \E n \in 1..MaxChunk : Write(n)
        \/ Truncate
        \/ Restart
        \/ \E k \in 1..MaxChunk : Read(k)
        \/ Done

Spec == Init /\ [][Next]_vars

\* ---------------------------------------------------------------- properties
TypeOK == /\ phase \in {"empty", "partial", "reset"}
          /\ pos <= Len(file) \/ rgen # gen \/ Len(file) < pos

NewlineIds(f) == {f[i][1] : i \in {j \in 1..Len(f) : f[j][2] = "nl"}}
DeliveredIds == {delivered[i].id : i \in 1..Len(delivered)}

\* Every complete line is delivered exactly once, in order, whole; a partial
\* line is never delivered; once the reader has caught up with the current
\* file, every complete line in it has been delivered.
ExactlyOnce ==
  /\ \A i \in 1..Len(delivered) : delivered[i].n = LineLen
  /\ \A i, j \in 1..Len(delivered) : i < j => delivered[i].id < delivered[j].id
  /\ (rgen = gen /\ pos = Len(file)) => NewlineIds(file) \subseteq DeliveredIds
=============================================================================

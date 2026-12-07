---- MODULE LogTail_TTrace_1796607980 ----
EXTENDS Sequences, LogTail, TLCExt, Toolbox, Naturals, TLC

_expression ==
    LET LogTail_TEExpression == INSTANCE LogTail_TEExpression
    IN LogTail_TEExpression!expression
----

_trace ==
    LET LogTail_TETrace == INSTANCE LogTail_TETrace
    IN LogTail_TETrace!trace
----

_inv ==
    ~(
        TLCGet("level") = Len(_TETrace)
        /\
        phase = ("empty")
        /\
        gen = (0)
        /\
        buf = (<<>>)
        /\
        file = (<<<<1, "c">>>>)
        /\
        trunc = (0)
        /\
        pos = (1)
        /\
        wpos = (1)
        /\
        delivered = (<<[n |-> 1, id |-> 1]>>)
        /\
        rgen = (0)
    )
----

_init ==
    /\ wpos = _TETrace[1].wpos
    /\ pos = _TETrace[1].pos
    /\ gen = _TETrace[1].gen
    /\ rgen = _TETrace[1].rgen
    /\ buf = _TETrace[1].buf
    /\ phase = _TETrace[1].phase
    /\ file = _TETrace[1].file
    /\ trunc = _TETrace[1].trunc
    /\ delivered = _TETrace[1].delivered
----

_next ==
    /\ \E i,j \in DOMAIN _TETrace:
        /\ \/ /\ j = i + 1
              /\ i = TLCGet("level")
        /\ wpos  = _TETrace[i].wpos
        /\ wpos' = _TETrace[j].wpos
        /\ pos  = _TETrace[i].pos
        /\ pos' = _TETrace[j].pos
        /\ gen  = _TETrace[i].gen
        /\ gen' = _TETrace[j].gen
        /\ rgen  = _TETrace[i].rgen
        /\ rgen' = _TETrace[j].rgen
        /\ buf  = _TETrace[i].buf
        /\ buf' = _TETrace[j].buf
        /\ phase  = _TETrace[i].phase
        /\ phase' = _TETrace[j].phase
        /\ file  = _TETrace[i].file
        /\ file' = _TETrace[j].file
        /\ trunc  = _TETrace[i].trunc
        /\ trunc' = _TETrace[j].trunc
        /\ delivered  = _TETrace[i].delivered
        /\ delivered' = _TETrace[j].delivered

\* Uncomment the ASSUME below to write the states of the error trace
\* to the given file in Json format. Note that you can pass any tuple
\* to `JsonSerialize`. For example, a sub-sequence of _TETrace.
    \* ASSUME
    \*     LET J == INSTANCE Json
    \*         IN J!JsonSerialize("LogTail_TTrace_1796607980.json", _TETrace)

=============================================================================

 Note that you can extract this module `LogTail_TEExpression`
  to a dedicated file to reuse `expression` (the module in the 
  dedicated `LogTail_TEExpression.tla` file takes precedence 
  over the module `LogTail_TEExpression` below).

---- MODULE LogTail_TEExpression ----
EXTENDS Sequences, LogTail, TLCExt, Toolbox, Naturals, TLC

expression == 
    [
        \* To hide variables of the `LogTail` spec from the error trace,
        \* remove the variables below.  The trace will be written in the order
        \* of the fields of this record.
        wpos |-> wpos
        ,pos |-> pos
        ,gen |-> gen
        ,rgen |-> rgen
        ,buf |-> buf
        ,phase |-> phase
        ,file |-> file
        ,trunc |-> trunc
        ,delivered |-> delivered
        
        \* Put additional constant-, state-, and action-level expressions here:
        \* ,_stateNumber |-> _TEPosition
        \* ,_wposUnchanged |-> wpos = wpos'
        
        \* Format the `wpos` variable as Json value.
        \* ,_wposJson |->
        \*     LET J == INSTANCE Json
        \*     IN J!ToJson(wpos)
        
        \* Lastly, you may build expressions over arbitrary sets of states by
        \* leveraging the _TETrace operator.  For example, this is how to
        \* count the number of times a spec variable changed up to the current
        \* state in the trace.
        \* ,_wposModCount |->
        \*     LET F[s \in DOMAIN _TETrace] ==
        \*         IF s = 1 THEN 0
        \*         ELSE IF _TETrace[s].wpos # _TETrace[s-1].wpos
        \*             THEN 1 + F[s-1] ELSE F[s-1]
        \*     IN F[_TEPosition - 1]
    ]

=============================================================================



Parsing and semantic processing can take forever if the trace below is long.
 In this case, it is advised to uncomment the module below to deserialize the
 trace from a generated binary file.

\*
\*---- MODULE LogTail_TETrace ----
\*EXTENDS IOUtils, LogTail, TLC
\*
\*trace == IODeserialize("LogTail_TTrace_1796607980.bin", TRUE)
\*
\*=============================================================================
\*

---- MODULE LogTail_TETrace ----
EXTENDS LogTail, TLC

trace == 
    <<
    ([phase |-> "empty",gen |-> 0,buf |-> <<>>,file |-> <<>>,trunc |-> 0,pos |-> 0,wpos |-> 0,delivered |-> <<>>,rgen |-> 0]),
    ([phase |-> "empty",gen |-> 0,buf |-> <<>>,file |-> <<<<1, "c">>>>,trunc |-> 0,pos |-> 0,wpos |-> 1,delivered |-> <<>>,rgen |-> 0]),
    ([phase |-> "empty",gen |-> 0,buf |-> <<>>,file |-> <<<<1, "c">>>>,trunc |-> 0,pos |-> 1,wpos |-> 1,delivered |-> <<[n |-> 1, id |-> 1]>>,rgen |-> 0])
    >>
----


=============================================================================

---- CONFIG LogTail_TTrace_1796607980 ----
CONSTANTS
    Lines = 4
    LineLen = 2
    MaxChunk = 3
    MaxTrunc = 2
    PARSE_PARTIAL = TRUE

INVARIANT
    _inv

CHECK_DEADLOCK
    \* CHECK_DEADLOCK off because of PROPERTY or INVARIANT above.
    FALSE

INIT
    _init

NEXT
    _next

CONSTANT
    _TETrace <- _trace

ALIAS
    _expression
=============================================================================
\* Generated on Mon Dec 07 01:46:20 UTC 2026
---------------------------- MODULE ApprovalGate ----------------------------
(* Design model, not product code. Approval, single use, crash, revocation, motion lease and take-over of the agent gate.
   The network and the agent are hostile: approvals can be replayed for ever, and what a pending request says can be
   changed after the person has seen it. A goal that the gate sent may be accepted by the navigation stack at any later
   time, also after the gate crashed. Every protection has a name; putting the name in Off removes it, so each invariant
   can be shown to depend on the protection that is meant to give it. *)
EXTENDS Naturals, FiniteSets

CONSTANTS Off,        \* protections that are removed
          MaxTime, MaxTaps, MaxReqs, MaxCrashes,
          TTL,        \* longest time from request to start
          L           \* motion lease: the mux blocks autonomous motion when the last refresh is older

On(p) == p \notin Off
Acts == {"good", "evil"}          \* the person approves only what is shown as "good"
Goal(o, a, t) == [origin |-> o, act |-> a, tap |-> t, stale |-> FALSE, at |-> 0]
None == Goal("none", "none", 0)

VARIABLES now,
          up, epoch, mode,        \* gate process. mode: "open" (no agent goal), "agent", "blocked" (after a revocation)
          cur,                    \* the goal that the gate stands behind (memory)
          pend, nextId, chosen,   \* requests; decided but not started yet (memory)
          revAgent, revHuman, log,\* on disk
          sent, nav,              \* goals on their way; the goal that the navigation stack follows. Both survive the gate
          leaseAt, took,          \* in the mux: last refresh; a person took over and has not handed back
          msgs,                   \* signed approvals; the attacker keeps them all
          taps, exec, crashes, downAt, revAt   \* history, for the invariants only
gate == <<up, epoch, mode, cur, pend, nextId, chosen>>
disk == <<revAgent, revHuman, log>>
robot == <<sent, nav>>
mux == <<leaseAt, took>>
hist == <<taps, exec, crashes, downAt, revAt>>
vars == <<now, gate, disk, robot, mux, msgs, hist>>

Init == /\ now = 0 /\ up = TRUE /\ epoch = 1 /\ mode = "open" /\ cur = 0 /\ pend = {} /\ nextId = 1 /\ chosen = {}
        /\ revAgent = FALSE /\ revHuman = FALSE /\ log = {} /\ sent = {} /\ nav = None /\ leaseAt = 0 /\ took = FALSE
        /\ msgs = {} /\ taps = {} /\ exec = {} /\ crashes = 0 /\ downAt = 0 /\ revAt = 0

LeaseValid == IF On("lease") THEN now - leaseAt <= L ELSE TRUE
AgentMoves == nav.origin = "agent" /\ LeaseValid /\ (On("latch") => ~took)

Tick == now < MaxTime /\ now' = now + 1 /\ UNCHANGED <<gate, disk, robot, mux, msgs, hist>>

\* The gate refreshes the lease only while it knows the active goal and stands behind it, or while the goal is nobody
\* of the agent's. It recognises goals of its own past life because their ids are on disk before they are sent.
Refresh == /\ up /\ mode # "blocked"
           /\ (On("known_goal") /\ nav.origin = "agent" /\ nav.tap \in log) => (mode = "agent" /\ nav.tap = cur)
           /\ leaseAt' = now /\ UNCHANGED <<now, gate, disk, robot, took, msgs, hist>>

\* The agent says `text`; the request does `act`.
Request(act, text) ==
  /\ up /\ ~revAgent /\ nextId <= MaxReqs
  /\ pend' = pend \cup {[id |-> nextId, act |-> act, text |-> text, at |-> now]} /\ nextId' = nextId + 1
  /\ UNCHANGED <<now, up, epoch, mode, cur, chosen, disk, robot, mux, msgs, hist>>

\* A pending request is changed after it was shown (hostile agent, or a gate that keeps a reference, not a copy).
Swap(r, act) == /\ up /\ r \in pend /\ act # r.act /\ pend' = (pend \ {r}) \cup {[r EXCEPT !.act = act]}
                /\ UNCHANGED <<now, up, epoch, mode, cur, nextId, chosen, disk, robot, mux, msgs, hist>>

\* The person looks at a request and signs it. What they see comes from the action itself, not from the agent's text.
Tap(r) ==
  LET shown == IF On("display") THEN r.act ELSE r.text
      n == Cardinality(taps) + 1 IN
  /\ up /\ r \in pend /\ shown = "good" /\ n <= MaxTaps
  /\ taps' = taps \cup {[n |-> n, shown |-> shown]}
  /\ msgs' = msgs \cup {[id |-> r.id, epoch |-> epoch, act |-> r.act, tap |-> n]}
  /\ UNCHANGED <<now, gate, disk, robot, mux, exec, crashes, downAt, revAt>>

Allowed(at) == /\ On("ttl") => now - at <= TTL
               /\ On("revoke_agent") => ~revAgent
               /\ On("revoke_human") => ~revHuman

\* The gate accepts an approval. It is used up here, and the decision is on disk before anything can move.
Decide(r, m) ==
  /\ up /\ mode = "open" /\ chosen = {} /\ r \in pend /\ m \in msgs /\ m.id = r.id /\ Allowed(r.at)
  /\ On("epoch") => m.epoch = epoch
  /\ On("bind") => m.act = r.act
  /\ pend' = IF On("once") THEN pend \ {r} ELSE pend
  /\ chosen' = {[act |-> r.act, tap |-> m.tap, at |-> r.at]}
  /\ log' = IF On("log_first") THEN log \cup {m.tap} ELSE log
  /\ UNCHANGED <<now, up, epoch, mode, cur, nextId, revAgent, revHuman, robot, mux, msgs, hist>>

\* The goal leaves the gate. The navigation stack accepts it now, later, or never.
Start(c) ==
  /\ up /\ mode = "open" /\ c \in chosen /\ Allowed(c.at)
  /\ On("ask_latch") => ~took
  /\ chosen' = {} /\ mode' = "agent" /\ cur' = c.tap /\ sent' = sent \cup {Goal("agent", c.act, c.tap)}
  /\ exec' = exec \cup {[k |-> Cardinality(exec) + 1, act |-> c.act, tap |-> c.tap, late |-> now - c.at,
                         revoked |-> revAgent \/ revHuman, during |-> took]}
  /\ UNCHANGED <<now, up, epoch, pend, nextId, disk, nav, mux, msgs, taps, crashes, downAt, revAt>>
Accept(g) == /\ g \in sent /\ sent' = sent \ {g} /\ nav' = [g EXCEPT !.at = now]
             /\ UNCHANGED <<now, gate, disk, mux, msgs, hist>>

\* Only without "log_first": the record is written some time after the start.
LogLate == /\ up /\ ~On("log_first") /\ log' = log \cup {e.tap : e \in exec}
           /\ UNCHANGED <<now, gate, revAgent, revHuman, robot, mux, msgs, hist>>

GateForgets == IF up /\ mode = "agent" THEN mode' = "open" /\ cur' = 0 ELSE UNCHANGED <<mode, cur>>
Finish == /\ nav # None /\ nav' = None
          /\ (IF nav.tap = cur THEN GateForgets ELSE UNCHANGED <<mode, cur>>)
          /\ UNCHANGED <<now, up, epoch, pend, nextId, chosen, disk, sent, mux, msgs, hist>>
\* Another program on the robot, or a person at the operator station, gives the navigation stack its own goal.
OperatorGoal == /\ nav.origin # "operator" /\ nav' = Goal("operator", "good", 0) /\ GateForgets
                /\ UNCHANGED <<now, up, epoch, pend, nextId, chosen, disk, sent, mux, msgs, hist>>

Crash == /\ up /\ crashes < MaxCrashes /\ up' = FALSE /\ crashes' = crashes + 1 /\ downAt' = now
         /\ mode' = "open" /\ cur' = 0 /\ pend' = {} /\ chosen' = {} /\ nextId' = 1
         /\ UNCHANGED <<now, epoch, disk, robot, mux, msgs, taps, exec, revAt>>
Restart == /\ ~up /\ up' = TRUE /\ epoch' = epoch + 1
           /\ UNCHANGED <<now, mode, cur, pend, nextId, chosen, disk, robot, mux, msgs, hist>>

Revoke(agent, human) ==
  /\ ~revAgent /\ ~revHuman /\ (agent \/ human) /\ revAgent' = agent /\ revHuman' = human /\ revAt' = now
  /\ (IF On("revoke_stops") /\ up /\ mode = "agent" THEN mode' = "blocked" /\ cur' = 0 ELSE UNCHANGED <<mode, cur>>)
  /\ UNCHANGED <<now, up, epoch, pend, nextId, chosen, log, robot, mux, msgs, taps, exec, crashes, downAt>>
CancelConfirmed == /\ up /\ mode = "blocked" /\ nav' = None /\ mode' = "open"
                   /\ UNCHANGED <<now, up, epoch, cur, pend, nextId, chosen, disk, sent, mux, msgs, hist>>

\* A person takes the remote control. The mux sees this itself, also while the gate is down.
TakeOver == /\ ~took /\ took' = TRUE /\ nav' = [nav EXCEPT !.stale = TRUE] /\ sent' = {[g EXCEPT !.stale = TRUE] : g \in sent}
            /\ UNCHANGED <<now, gate, disk, leaseAt, msgs, hist>>
\* The gate notices and drops its goal.
Notice == /\ up /\ took /\ mode = "agent" /\ mode' = "open" /\ cur' = 0
          /\ UNCHANGED <<now, up, epoch, pend, nextId, chosen, disk, robot, mux, msgs, hist>>
\* Autonomy comes back only when the person says so, and only after the agent's old goal has ended.
HandBack == /\ took /\ took' = FALSE /\ (On("clear_first") => up /\ mode # "agent" /\ nav.origin # "agent")
            /\ UNCHANGED <<now, gate, disk, robot, leaseAt, msgs, hist>>

Next == \/ Tick \/ Refresh \/ Finish \/ OperatorGoal \/ Crash \/ Restart \/ CancelConfirmed \/ LogLate
        \/ TakeOver \/ Notice \/ HandBack \/ Revoke(TRUE, FALSE) \/ Revoke(FALSE, TRUE)
        \/ \E a \in Acts, t \in (IF On("display") THEN {"good"} ELSE Acts) : Request(a, t)
        \/ \E r \in pend : Tap(r) \/ (\E a \in Acts : Swap(r, a)) \/ (\E m \in msgs : Decide(r, m))
        \/ (\E c \in chosen : Start(c)) \/ (\E g \in sent : Accept(g))
Spec == Init /\ [][Next]_vars

---------------------------------------------------------------------------
\* What started is what a person saw and approved.
Approved == \A e \in exec : \E t \in taps : t.n = e.tap /\ t.shown = e.act
\* One tap starts at most one action, also after a restart.
Once == \A e, f \in exec : e.tap = f.tap => e = f
\* Nothing starts later than TTL after the request.
Fresh == \A e \in exec : e.late <= TTL
\* Nothing starts after the agent or the approver was revoked.
NotRevoked == \A e \in exec : ~e.revoked
\* Every start is already on disk.
Recorded == \A e \in exec : e.tap \in log
\* A goal that was accepted late can move the robot for at most one lease before the gate has noticed it.
JustAccepted == now - nav.at <= L
\* The agent's goal moves the robot only while the gate runs and stands behind it, or during one lease after that ended.
Supervised == AgentMoves => \/ up /\ mode = "agent" /\ nav.tap = cur
                            \/ JustAccepted
                            \/ now - leaseAt <= L /\ crashes > 0 /\ now - downAt <= L
                            \/ (revAgent \/ revHuman) /\ now - revAt <= L
RevokedStops == (AgentMoves /\ (revAgent \/ revHuman)) => now - revAt <= L \/ JustAccepted
\* A goal from before the take-over does not move the robot again, and nothing starts while the person has control.
NoResume == (AgentMoves /\ nav.stale) => JustAccepted
HumanFirst == \A e \in exec : ~e.during
=============================================================================

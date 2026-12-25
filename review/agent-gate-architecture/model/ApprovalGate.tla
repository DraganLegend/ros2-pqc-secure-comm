---------------------------- MODULE ApprovalGate ----------------------------
(* Design model, not product code. Approval, single use, crash, revocation and motion lease of the agent gate.
   The network and the agent are hostile: approvals can be replayed for ever, and what a pending request says can be
   changed after the person has seen it. Every protection has a name; putting the name in Off removes it, so each
   invariant can be shown to depend on the protection that is meant to give it. *)
EXTENDS Naturals, FiniteSets

CONSTANTS Off,        \* protections that are removed
          MaxTime, MaxTaps, MaxReqs, MaxCrashes,
          TTL,        \* longest time from request to start
          L           \* motion lease: the mux blocks autonomous motion when the last refresh is older

On(p) == p \notin Off
Acts == {"good", "evil"}          \* the person approves only what is shown as "good"
None == [origin |-> "none", act |-> "none", tap |-> 0]

VARIABLES now,
          up, epoch, mode,        \* gate process. mode: "blocked", "open" (no agent goal), "agent"
          pend, nextId,           \* memory of the gate, lost in a crash
          chosen,                 \* decided but not started yet (memory)
          revAgent, revHuman, log,\* on disk
          nav,                    \* goal that the navigation stack is following; it survives a crash of the gate
          leaseAt,                \* last refresh that the mux received
          msgs,                   \* signed approvals; the attacker keeps them all
          taps, exec, crashes, downAt, revAt   \* history, for the invariants only
vars == <<now, up, epoch, mode, pend, nextId, chosen, revAgent, revHuman, log, nav, leaseAt, msgs, taps, exec,
          crashes, downAt, revAt>>

Init == /\ now = 0 /\ up = TRUE /\ epoch = 1 /\ mode = "open" /\ pend = {} /\ nextId = 1 /\ chosen = {}
        /\ revAgent = FALSE /\ revHuman = FALSE /\ log = {} /\ nav = None /\ leaseAt = 0 /\ msgs = {} /\ taps = {}
        /\ exec = {} /\ crashes = 0 /\ downAt = 0 /\ revAt = 0

LeaseValid == IF On("lease") THEN now - leaseAt <= L ELSE TRUE
AgentMoves == nav.origin = "agent" /\ LeaseValid

Tick == now < MaxTime /\ now' = now + 1
        /\ UNCHANGED <<up, epoch, mode, pend, nextId, chosen, revAgent, revHuman, log, nav, leaseAt, msgs, taps, exec, crashes, downAt, revAt>>

Refresh == /\ up /\ mode # "blocked" /\ leaseAt' = now
           /\ UNCHANGED <<now, up, epoch, mode, pend, nextId, chosen, revAgent, revHuman, log, nav, msgs, taps, exec, crashes, downAt, revAt>>

\* The agent says `text`; the request does `act`.
Request(act, text) ==
  /\ up /\ ~revAgent /\ nextId <= MaxReqs
  /\ pend' = pend \cup {[id |-> nextId, act |-> act, text |-> text, at |-> now]}
  /\ nextId' = nextId + 1
  /\ UNCHANGED <<now, up, epoch, mode, chosen, revAgent, revHuman, log, nav, leaseAt, msgs, taps, exec, crashes, downAt, revAt>>

\* A pending request is changed after it was shown (hostile agent, or a gate that keeps a reference, not a copy).
Swap(r, act) ==
  /\ up /\ r \in pend /\ act # r.act
  /\ pend' = (pend \ {r}) \cup {[r EXCEPT !.act = act]}
  /\ UNCHANGED <<now, up, epoch, mode, nextId, chosen, revAgent, revHuman, log, nav, leaseAt, msgs, taps, exec, crashes, downAt, revAt>>

\* The person looks at a request and signs it. What they see comes from the action itself, not from the agent's text.
Tap(r) ==
  LET shown == IF On("display") THEN r.act ELSE r.text
      n == Cardinality(taps) + 1 IN
  /\ up /\ r \in pend /\ shown = "good" /\ n <= MaxTaps
  /\ taps' = taps \cup {[n |-> n, shown |-> shown, at |-> r.at]}
  /\ msgs' = msgs \cup {[id |-> r.id, epoch |-> epoch, act |-> r.act, tap |-> n]}
  /\ UNCHANGED <<now, up, epoch, mode, pend, nextId, chosen, revAgent, revHuman, log, nav, leaseAt, exec, crashes, downAt, revAt>>

\* The gate accepts an approval. It is used up here, and the decision is on disk before anything can move.
Decide(r, m) ==
  /\ up /\ mode = "open" /\ chosen = {} /\ r \in pend /\ m \in msgs /\ m.id = r.id
  /\ On("epoch") => m.epoch = epoch
  /\ On("bind") => m.act = r.act
  /\ On("ttl") => now - r.at <= TTL
  /\ On("revoke_agent") => ~revAgent
  /\ On("revoke_human") => ~revHuman
  /\ pend' = IF On("once") THEN pend \ {r} ELSE pend
  /\ chosen' = {[act |-> r.act, tap |-> m.tap, at |-> r.at]}
  /\ log' = IF On("log_first") THEN log \cup {m.tap} ELSE log
  /\ UNCHANGED <<now, up, epoch, mode, nextId, revAgent, revHuman, nav, leaseAt, msgs, taps, exec, crashes, downAt, revAt>>

Start(c) ==
  /\ up /\ mode = "open" /\ c \in chosen
  /\ On("ttl") => now - c.at <= TTL
  /\ On("revoke_agent") => ~revAgent
  /\ On("revoke_human") => ~revHuman
  /\ chosen' = {} /\ mode' = "agent" /\ nav' = [origin |-> "agent", act |-> c.act, tap |-> c.tap] /\ leaseAt' = now
  /\ exec' = exec \cup {[k |-> Cardinality(exec) + 1, act |-> c.act, tap |-> c.tap, late |-> now - c.at,
                         revoked |-> revAgent \/ revHuman]}
  /\ UNCHANGED <<now, up, epoch, pend, nextId, revAgent, revHuman, log, msgs, taps, crashes, downAt, revAt>>

\* Only without "log_first": the record is written some time after the start.
LogLate == /\ up /\ ~On("log_first") /\ log' = log \cup {e.tap : e \in exec}
           /\ UNCHANGED <<now, up, epoch, mode, pend, nextId, chosen, revAgent, revHuman, nav, leaseAt, msgs, taps, exec, crashes, downAt, revAt>>

Finish == /\ nav # None /\ nav' = None /\ mode' = IF up /\ mode = "agent" THEN "open" ELSE mode
          /\ UNCHANGED <<now, up, epoch, pend, nextId, chosen, revAgent, revHuman, log, leaseAt, msgs, taps, exec, crashes, downAt, revAt>>

\* Another program on the robot, or a person at the operator station, gives the navigation stack its own goal.
OperatorGoal == /\ nav.origin # "operator" /\ nav' = [origin |-> "operator", act |-> "good", tap |-> 0]
                /\ mode' = IF up /\ mode = "agent" THEN "open" ELSE mode
                /\ UNCHANGED <<now, up, epoch, pend, nextId, chosen, revAgent, revHuman, log, leaseAt, msgs, taps, exec, crashes, downAt, revAt>>

Crash == /\ up /\ crashes < MaxCrashes /\ up' = FALSE /\ crashes' = crashes + 1 /\ downAt' = now
         /\ pend' = {} /\ chosen' = {} /\ nextId' = 1
         /\ UNCHANGED <<now, epoch, mode, revAgent, revHuman, log, nav, leaseAt, msgs, taps, exec, revAt>>

\* Nobody knows whose goal the navigation stack is following now. Stay blocked until it is cancelled.
Restart == /\ ~up /\ up' = TRUE /\ epoch' = epoch + 1 /\ mode' = IF On("cancel_first") THEN "blocked" ELSE "open"
           /\ UNCHANGED <<now, pend, nextId, chosen, revAgent, revHuman, log, nav, leaseAt, msgs, taps, exec, crashes, downAt, revAt>>

CancelConfirmed == /\ up /\ mode = "blocked" /\ nav' = None /\ mode' = "open"
                   /\ UNCHANGED <<now, up, epoch, pend, nextId, chosen, revAgent, revHuman, log, leaseAt, msgs, taps, exec, crashes, downAt, revAt>>

Revoke(agent, human) ==
  /\ ~revAgent /\ ~revHuman /\ (agent \/ human)
  /\ revAgent' = agent /\ revHuman' = human /\ revAt' = now
  /\ mode' = IF On("revoke_stops") /\ up /\ mode = "agent" THEN "blocked" ELSE mode
  /\ UNCHANGED <<now, up, epoch, pend, nextId, chosen, log, nav, leaseAt, msgs, taps, exec, crashes, downAt>>

Next == \/ Tick \/ Refresh \/ Finish \/ OperatorGoal \/ Crash \/ Restart \/ CancelConfirmed \/ LogLate
        \/ \E a \in Acts, t \in (IF On("display") THEN {"good"} ELSE Acts) : Request(a, t)
        \/ \E r \in pend : Tap(r) \/ (\E a \in Acts : Swap(r, a)) \/ (\E m \in msgs : Decide(r, m))
        \/ \E c \in chosen : Start(c)
        \/ Revoke(TRUE, FALSE) \/ Revoke(FALSE, TRUE)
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
\* The agent's goal moves the robot only while the gate runs and stands behind it, or during one lease after that ended.
Supervised == AgentMoves => \/ up /\ mode = "agent"
                            \/ crashes > 0 /\ now - downAt <= L
                            \/ (revAgent \/ revHuman) /\ now - revAt <= L
RevokedStops == (AgentMoves /\ (revAgent \/ revHuman)) => now - revAt <= L
=============================================================================

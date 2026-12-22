# Approval Lifecycle Authority: States and Precedence

Demo only. Sample data. Role is simulated. No login. Identity is not verified. Hash chain detects edits. It does not prove identity or authority. Not a production tool.

## The 7 States

1. PROPOSED: Use case submitted; evidence is still being assembled.
2. APPROVED: Live within the evidence validity window and before expiry.
3. WATCH: A soft threshold, drift signal, or vendor notice crossed; still live with clock running.
4. RESTRICTED: Live under explicit conditions (volume cap, human review, segment block).
5. SUSPENDED: Paused; no new decisions until resumption conditions and sign-off are met.
6. EXPIRED: Evidence validity or expiry date passed; lapses automatically with no human action.
7. RETIRED: Permanently closed; history is sealed.

## Precedence Rules

- Strictness order (lowest to highest):
  PROPOSED (0) < APPROVED (1) < WATCH (2) < RESTRICTED (3) < SUSPENDED (4) < EXPIRED (5) < RETIRED (6).
- Material change floor: A material change on any live state (APPROVED, WATCH, RESTRICTED, SUSPENDED)
  invalidates prior evidence and moves the model to at least WATCH. It never weakens a stricter
  state such as RESTRICTED or SUSPENDED.
- No approval without expiry and pause authority: Moving to APPROVED requires an expiry date
  and a named pause authority role.
- Urgency is not authority: Business urgency cannot override SUSPENDED.
- Expiry wins automatically: Passing the expiry date moves any live state to EXPIRED without
  requiring a human approval click.
- No self-clearance on resume: Leaving SUSPENDED requires every resumption condition met,
  refreshed evidence, and sign-off by the same authority or higher (never an unranked or lower role).

## Role Authority Ranks

- Payments Risk Lead: 2
- Model Risk Owner: 2
- Vendor Risk Lead: 2
- Head of Model Risk: 3
- Chief Risk Officer: 4
- Model Risk Committee: 5
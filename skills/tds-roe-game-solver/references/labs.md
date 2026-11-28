# Lab games

To play any lab by hand: `ctl lab <spot>`, `ctl labdoc <name>`, read the saved page for the actions and the body
each one takes, `ctl labcall <name> task`, solve, use a free check if offered, then submit. The four below were seen
in practice; their rules change between levels and versions, so read what you receive.

Each lab page publishes its own API "for agents and scripts": `POST /maze/api/lab/<name>/<action>` with the ticket
from the task link as a bearer token. The ticket lasts two hours. The engine handles tickets; you never need them.

Before playing a lab by hand, read `ctl labs`: if it is listed as `running`, the engine is already playing it, so
leave it. With `auto off` or `auto explore` the engine starts no new lab by itself.

## Contents
1. API desk (live stream)  2. Bug bounty  3. Incident desk  4. Food stall  5. A new lab

## 1. API desk: live stream

`stream check` runs the rules on the lab's sample messages without using your attempt. `stream start` begins the
one attempt (it refuses to start when under 90% of samples are answered correctly).

Files in `runs/desk/`:
- `stream_rules.py`: your editable copy. `handle(seq, body, notices, state)` returns the reply, `None` when no
  reply is due, or raises `Unknown`. Saved changes load within a second; messages it could not answer are retried.
- `stream-notices.txt`: every rule change and the message number it applies from.
- `stream-status.json`: score and the unanswered messages.

Changes seen in practice, already covered: item lists, currencies with rates, coupons, refunds (and their errors),
a second order format, repeated messages, merchandise tax, cancellations, loyalty points. Rates and percentages are
read from the notice text, so a new number needs no edit; a new field or message type does.

How to edit well, under time pressure:
1. Read the whole notice. Order of operations matters ("convert after the coupon, then round").
2. Add the new field to the allowed set in the right function, then the rule. Keep `Unknown` for anything else.
3. Money: compute in integers or round once at the end, half up.
4. Save. Watch for `stream: rules reloaded` and no new `STREAM WRONG REPLY`.

A wrong or missing reply earns nothing and lowers a reliability multiplier; later waves are worth more.

## 2. Bug bounty

`bugs task` writes `bugs-task.json`: rules, inputs, worked examples, the maximum number of tests.

1. Write `bugs-reference.py` with `def expected(case: dict)` implementing the rules exactly. The engine refuses to
   send anything while it disagrees with a worked example.
2. Write `bugs-tests.json`: `[{"input": {...}}, ...]`; expected values are filled in from your reference.
3. `bugs check` (first check of a level is free) reports which faulty versions survived and their area.
4. For each surviving area add tests aimed at it, read what the next check costs, and repeat while it pays.
5. `bugs submit`.

Where faults hide, in order of how often they were caught:
- each boundary: the value, one below, one above (slab edges, "or more" against "more than")
- the minimum or maximum rule, applied and not applied, for every customer type
- rounding that lands exactly on a half
- one rule combined with each category (member and non-member, each tier)
- zero, empty lists, the largest allowed input, and the rejection case
- inputs the rules allow but no example shows (a missing optional field, a negative adjustment): easy to overlook
- order of operations: a case where doing tax before the discount changes the result

## 3. Incident desk

Automatic. It buys the service table and failed-order traces, names a cause only on a clear signal (a slow CDN city,
inventory lag, coupon retries, a failing payment provider, crash traces, database load) and chooses the matching
action. If it says "no clear signal", the level is left for you: play it with `lab incident` after looking at the
page, or leave it.

## 4. Food stall

Automatic. Demand is fitted from the history (sold-out rows count as "at least this much"), quantities follow the
profit-maximising quantile, and kitchen minutes are respected. Practice quality was 0.82 to 0.93.

## 5. A new lab

There is no built-in player and none is needed: play it with `labdoc` and `labcall`, or write a script
([driving.md](driving.md)). Read the whole page first: what costs a try, what is free, what can only happen once,
and when it ends. Do the free or repeatable actions first to learn the reply shapes.

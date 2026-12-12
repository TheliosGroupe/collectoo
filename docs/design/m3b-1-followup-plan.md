# M3b-1 follow-up — plan

Base: PR #59 (M3b-1, branch `claude/loving-clarke-u1b205`, head 56a9308). Brief of 2026-12-12, section C « M3b-1
follow-up », rules B4 and B5. Design `docs/design/m3-calculation.md` §3.1 (L441-9 row), §8.2, §18, §19 (OQ-62); ADR-0015.
Order: this plan, then tests seen failing on 56a9308, then code, then each fix's mutant planted back and seen killed.

## 1. Dirty-marking triggers: `enable_nestloop = off` (B5)

**Problem.** Three statement triggers join a transition table's old rows with its new rows:
`private.engine_dirty_after_confirmation` (on `public.account`), `private.engine_dirty_after_party` (on `public.party`,
also joined with `public.account_party`) and `private.engine_dirty_after_billing_identity` (on `public.billing_identity`,
update). A transition table has no index. plpgsql keeps the plan of a trigger statement for the session. A small first
update caches a nested loop, and that loop is quadratic on a later bulk update. Brief repro: 20,000 parties,
`update public.party set public_body = true where display_name like 'R13P%'`. It takes 1.3 s in a fresh session,
29.8 s after a one-row update in the same session, and 1.2 s with the setting. Re-measured here on 56a9308: 1,275 ms
fresh, **31,191 ms** after a one-row update, 1,351 ms fresh again; with the fix 1,256 / 1,260 / 1,264 ms
(`docs/benchmarks/engine.md`).

**Fix.** A migration, `20261209090000_engine_dirty_nestloop.sql`. It sorts after #59's last one, `20261208090100`.
- `engine_dirty_after_party` is rewritten as two statements:
  1. the changed parties, found by a hash join of the transition tables;
  2. their files, by `account_party.party_id = any (…)` through `account_party_party_idx`.

  The second statement has no join, so it needs no nested loop and reads no more than its key. It runs with
  `set enable_nestloop = off` and `set enable_seqscan = off`; the second setting keeps the read on the index whatever the
  table's statistics.
- `engine_dirty_after_confirmation` and `engine_dirty_after_billing_identity` get `alter function […] set
  enable_nestloop = off`. Their bodies are unchanged.
- Found on the way (B5, every read keyed): the billing identity's read of its owner's files
  (`claim_ownership_period.owner_organization_id = any (…)`) has no index and reads every servicer's ownership periods.
  A new index `claim_ownership_period_owner_idx (owner_organization_id, account_id)` and `enable_seqscan = off` on that
  function, as the party's. EXPLAIN at 50k in §5.
- The marking function they call (`engine_summary_mark`) runs under the caller's setting. It joins nothing
  (`a.id = any (…)`, `enable_seqscan = off`), so it needs no nested loop back on.

**Tests** (pgTAP `053a_engine_dirty_nestloop.test.sql`, seen failing on 56a9308):
- a catalogue guard: no trigger function that names both of its trigger's transition tables lacks `enable_nestloop =
  off` (five such triggers today; the two payment ones already had it);
- the three functions' settings are pinned (search_path kept);
- a one-row update followed by a bulk update in the same session marks exactly the changed parties' files, and reads
  `account_party` by its index only (`pg_stat_xact_user_tables`: no sequential scan, 3 rows fetched);
- a one-file confirmation, then a bulk one, mark exactly their files;
- the owner's billing identity (insert, then its flag) marks the files it owns, reading `claim_ownership_period` with no
  sequential scan;
- the other marks are unchanged (053).

Mutants, each seen failing: the party's old body (one joined statement), the confirmation without the setting, the
owner index dropped, the billing identity without `enable_seqscan = off`.

## 2. B4: allocations at the earlier of the booking and value dates

**Rule (founder question 25, default corrected 2026-12-04).** The engine dates a bank payment at the earlier of its
booking date and its value date. The plan assumed this claims less; it matches `private.encaissement_date =
least(booking, value)` (founder #2, OQ-36). It applies to every pack, B2B included. (As built since review rounds 5
and 6, §10 and §11: the earlier date is used only when the file so read claims no more than at its booking dates on the
calculation date.)

Texts read on LibreJustice on 2026-12-12:
- C. com. L441-9 I, version 2019-04-26 → 2026-12-31 and version from 2027-01-01 (the sentence is word for word the same
  in both): « Le règlement est réputé réalisé à la date à laquelle les fonds sont mis, par le client, à la disposition du
  bénéficiaire ou de son subrogé. »
- Cass. 1re civ., 23 juin 1993, 91-14.472 (Bull. n° 229, rejet). A term of a life annuity; the delay of the
  commandement expired on 6 June 1985; the debtors gave their savings bank the transfer order on 5 June; the sum was
  credited on 11 June to the account of the persons « qui avaient reçu mandat de percevoir cette somme ». The court held
  « le virement ne vaut paiement que lorsqu'il a été effectivement réalisé par l'inscription de son montant au compte du
  bénéficiaire », and that the court of appeal « en a justement déduit que le paiement était tardif ».

Neither text says whether the date of « mise à disposition » or of « inscription » is the booking date or the value
date on our dedicated account. So no text decides, and the conservative default applies:
- the earlier date;
- « à vérifier » on the card;
- founder question 25 in PROGRESS;
- OQ-62, already open for counsel, with its default corrected in COMPLIANCE.

**Where the engine's loader dates an allocation** (`engine_db._Batch._ledger`, 56a9308). Every place found:
1. an allocation becomes `CashEvent(date = x.day)`, the entry's `effective_date`;
2. a reversal of an allocation gives `returned_on = x.day` through the `returned` map;
3. the ledger figures (`sums`, `effective_date <= as_of`) are the ledger's own figures, not the engine's, and stay as
   they are.

Nothing else in the loader dates cash. The harness (`engine.harness._cash`) dates the golden cases' cash, and
`engine_bench` builds synthetic facts, not ledger ones.

**How the ledger dates them** (`jobs/allocation.plan_all`): `at = max(booking, servicing start, not_before)`, where
`not_before` is the latest date of a reversal of the payment's entries dated after the entry it reverses. Désimputer
(`public.reverse_allocation`, key `unalloc:<entry>`) reverses at the allocation's own date. A bank return
(`debit_post_rows`, key `return:<line>:<entry>`) reverses every live allocation of the payment, on every file, at
`greatest(return date, allocation date)`. These are the only paths that reverse an allocation: every `ledger_reverse`
call site uses the key prefix `return:`, `unalloc:` or `refund_bounce:`, and `refund_bounce` reverses refunds.

**The mapping** (pure functions `facts.payment_day`, `engine_db.allocation_day`, `engine_db.cash_days`; since review
round 3, `allocation_day` is folded into `cash_days` and `facts.read_days`, §8):
- E = `payment_day(booking, value) = min(booking, value or booking)`.
- An allocation is read at E when both hold:
  - the ledger dated it at the payment's booking date;
  - it was posted before the payment's first bank return of an allocation.

  Any other allocation keeps its ledger date. That covers the servicing start, and a re-allocation dated by a return.
- A reversal of an allocation:
  - keyed `unalloc:` returns it on its engine date: désimputer means « never allocated », and the interval is empty;
  - keyed `return:` keeps its own date;
  - with any other key, the file is blocked (`ledger_unsupported`). The loader never guesses.
- Nettings and direct payments have no value date and are unchanged.
- New keyed read, one set-based statement per batch: the payments' booking and value dates, and the time their first
  bank return of an allocation was posted.
  ```sql
  select p.id, p.booking_date, p.value_date, f.first_return
  from public.payment p
  left join (select r.payment_id, min(r.posted_at) as first_return
             from public.ledger_entry r
             join public.ledger_entry a on a.id = r.reverses_entry_id
             where r.payment_id = any (…) and r.entry_type = 'reversal'
               and a.entry_type = 'allocation' and r.idempotency_key like 'return:%'
             group by r.payment_id) f on f.payment_id = p.id
  where p.id = any (…)
  ```
  It goes through the payment primary key and an index of `ledger_entry` (`ledger_entry_payment_idx` or the reversal
  index), the reversals read once per batch. A first version with a correlated subquery ran its subplan once per
  payment; EXPLAIN at 50k in §5 and `docs/benchmarks/engine.md`.
- A card note `payment_value_date`, one per payment and day read earlier on the file (date = max(E, our servicing
  start), the day the replay counts it from, never a day it does not use; detail = the booking date): « paiement
  comptabilisé le 15/06/2026, retenu au 05/06/2026, sa date de valeur étant antérieure : à vérifier (question ouverte
  OQ-62). » (Review round 2, §7: the detail is « booking:value:cause » and the card names the value date and the day
  read.) Loader notes follow the replay's notes in the summary row. A désimputed payment (live no day) is not noted.

**Properties** (Hypothesis, the oracle keeping duplicates). Over generated histories of allocations, désimputer,
re-allocations and bank returns:
- every engine date is ≤ its ledger date and ≥ E;
- a désimputed allocation is live for zero days;
- from the booking date on, the engine's live allocations equal the ledger's, as a list;
- on no day does the engine hold more of a payment than its amount.

**Golden.** The harness gains `value_date` on a payment's cash row (`date` is the booking date; any other kind refuses
it). `b2b_invoice/flat-indemnity-per-invoice` gains P-A: 1 000,00 € on F-A, booked 2026-06-15, valued 2026-06-05.
- F-A's penalties come to 7,90 € (9,99 € at the booking date).
- Hand check at the value date, in exact fractions:
  - [05-02, 06-05), 34 days: 100000 × 7.86 % × 34 / 365 = 732.16… → 7,32 €;
  - P-A pays 7,32 € of penalty, then the €40, then 952,68 € of principal, which leaves 47,32 €;
  - [06-05, 07-01), 26 days: 4732 × 7.86 % × 26 / 365 = 26.49… → 0,26 €;
  - [07-01, 07-31), 30 days at 8,25 %: 4732 × 8.25 % × 30 / 365 = 32.08… → 0,32 €;
  - total 7,90 €.
- At the booking date it would be 9,48 € + 0,17 € + 0,34 € = 9,99 €.
- F-B is unchanged (4,95 € + 3,39 €). New totals (what remains due): principal 547,32 €, interest 8,92 € (16,24 €
  accrued, 7,32 € paid), indemnity 40,00 €, total 596,24 €.

**DB path** (`test_engine_summary_integration.py`): the same case, boarded, with P-A imported from a camt.053 statement
valued ten days before booking, equals the golden case. It also covers:
- désimputer then re-allocation;
- a partial bank return after the booking date, and one on the booking date;
- an unknown reversal key, which blocks;
- the note in the summary row.

E2E `file-calculation.spec.ts`: a payment valued before its booking (300,00 € to C2929, booked 16/11/2026, valued
06/11/2026) shows the note. Screenshots `m3-file-calc-value-date` (the card) on desktop and mobile.

## 3. CALCULATION_RULES §3.3, the `cgv_rate` row

The row quotes « inférieur au plancher, à vérifier », and the card never says that. The card says:
- note: « F-1 : taux des CGV 5,00 % inférieur au plancher légal du 2ᵈ semestre 2026 (8,25 %) : appliqué tel quel, à
  vérifier. »;
- terms line: « plancher légal ce semestre 8,25 % : inférieur au plancher, appliqué tel quel, à vérifier ».

The row is fixed to quote both. Design §13's creditor-terms line has the same fault (its quotes of the terms and the
floor were not the card's words) and is fixed too. A vitest guard (`card.test.ts`) checks that each « » quote on those
two lines and on the new CALCULATION_RULES « Payment date » row is text the card's functions produce, or a card's title.

## 4. Migration

Needed for §1 only: `20261209090000_engine_dirty_nestloop.sql`, forward-only (the three settings and the owner index).
§2 and §3 need none.

## 5. Runs

- The final runs of the brief.
- The 50k runs of the timed paths touched:
  - the nightly summary at 50k (budget 300 s; new keyed read, EXPLAIN). The scale test now values every other of its
    500 payments ten days before booking, so the new path runs at 50k, and checks that each such file is noted;
  - boarding confirmation (50k boarding);
  - the 20,000-party repro, before and after.
- Timings go in `docs/benchmarks/engine.md`.

## 6. As built: review round 1 (2026-12-12)

One medium and three lows (ADR-0015 « M3b-1 follow-up review round 1 »). Each was fixed tests first: every new test
failed on b0f1a49, and each fix's mutant was planted and killed.

- **F1, a netting dated between a payment's value date E and its booking date B.** The ledger applied the netting
  before allocating the payment. §2's mapping then read the payment at E, before the netting. The replay paid F-A in
  full, then the netting's own lines took 200,00 € from it again: F-A's principal ended at −200,00 €.
  - Both of the review's options are built:
    - (a) the loader and the harness read such an allocation at `facts.read_day(B, value, N) = max(E, min(B, N))`.
      N is the latest date of a netting of the file posted before the allocation (`ledger_entry.posted_at`; in a
      golden case, the cash `order`);
    - (b) the replay reserves every netting's lines from its date, so a payment read earlier takes only what they
      leave (`replay._reserve_nettings`, min over t ≥ D, I6).
  - Each option is needed:
    - (a) alone leaves a payment booked before a netting's date but allocated after it paying F-A in full;
    - (b) alone let a payment read at E with more than the file then owed leave a penalty day unpaid (40,00 € against
      39,97 €, on an amount the ledger could not have allocated).
  - Golden `b2b_invoice/netting-between-value-and-booking`: 92,12 €, against 93,44 € at the booking date (exact
    fractions in its header).
  - Hypothesis properties:
    - with the netting applied first, the total is at most the booking date's and no component goes below zero;
    - whichever was applied first, no component goes below zero;
    - a netting dated after both dates keeps its lines.
  - DB tests: the golden case through the database, and a payment booked before the netting's date.
  - Searching further, a netting posted after the allocation went below zero only on histories where the netting took
    more of the item than the payment had left it, which the ledger's availability forbids. Those orders are checked for
    « no component below zero » only.
- **F2.** A DB test of a second bank return; the first return decides (`min`).
- **F3.** A unit test and a DB test of a reversed netting and a reversed direct payment.
- **F4.** The payments' read is now `private.engine_payment_dates(uuid[])` (migration `20261209090100`, service role
  only).
  - Its settings: `enable_seqscan = off`; the payment by its key; its own entries by `ledger_entry_payment_idx`, fenced
    with `offset 0`; the reversed entry by its key.
  - A DB test under frozen, empty statistics.
  - pgTAP `053b` checks its settings and grants.
  - §2's SQL above is the first version. EXPLAIN at 50k is in `docs/benchmarks/engine.md`.

## 7. As built: review round 2 (2026-12-12)

One medium and seven lows (ADR-0015 « M3b-1 follow-up review round 2 »). Each was fixed tests first: the first four's
tests failed on 1df79dc (pure and DB), the four survivors' tests killed their mutants, and each fix's mutant was
planted and killed.

- **Round 1's bound (a) is dropped** (new:netting-bound-overrides-value-date, medium). B4 does not say a netting posted
  before the allocation moves the payment's day.
  - A netting not taken back never moves the day, whichever of the netting and the allocation was posted first, the
    netting dated before, between or after the payment's two dates. The reservation (b) alone keeps every item at or
    above zero and claims no more than the booking date, but for rounding: each interest line is rounded half-up on
    its own (D1) and the earlier date cuts a line elsewhere (522,11 € against 522,10 € on a file without netting).
    Round 2 wrote « one cent » from a Hypothesis search over files reading one payment earlier; round 3 found 2 cents
    with two payments read earlier and 3 with four, so no bound is claimed (§8). The claim properties, over files
    reading one payment earlier, allow one cent (`ROUNDING`).
  - Round 3 found other rises a payment must not be read inside (§8).
  - Golden `b2b_invoice/netting-between-value-and-booking`: P read at E, 90,80 € against 93,44 € at the booking date
    (round 1: 92,12 €).
  - Round 1's (b)-alone search (40,00 € against 39,97 €) used an amount the ledger could not have allocated; the
    Hypothesis files now keep the payment's allocation within what the ledger allows (at most the items' sum less the
    credit, or the sum when the netting is taken back by the booking date); a netting posted after the allocation that
    takes more of its item than the allocation left is one the ledger refuses (I6), and such histories are left out
    (`_ledger_allows`).
- **A netting taken back between the two dates bounds** (new:reversed-netting-bounds-and-reserves, low).
  - `facts.read_day(B, value, nettings)`: the payment's day, or the latest return R of a netting of the file with
    N < R ≤ B, if later. Returns come before payments on a day.
  - Read inside the netting, the payment left it the item it took until R; the item then owed that again: 51,12 €
    against 49,39 € at B. At R: 48,74 € (new golden `b2b_invoice/netting-returned-between-value-and-booking`).
  - The finding's suggested fix (a returned netting left out of N) was moot once N was dropped.
- **The harness's cash `order`** (new:harness-order-guard): a whole number, zero-padded to nine digits so the replay's
  text sort is the numbers'; anything else is refused. No order bounds a payment any more.
- **The card's note** (new:card-note-retained-reason): its detail is « booking:value:cause »; the card names the value
  date and, when another day is read, why (our servicing start, a netting taken back); a cause it does not know shows
  the day read, never called the value date.
- **Four survivors' tests**: a direct payment never moves the day (O3); a netting taken back after the booking keeps
  its lines (O5); the latest of two returns bounds (O6); a forward reversed by a bank return before the allocation
  leaves the payment at its value date (O14, DB).
- No migration, no new SQL read: the loader reads the nettings' reversals from the entries it already loads.

## 8. As built: review round 3 (2026-12-13)

Two mediums and three lows (ADR-0015 « M3b-1 follow-up review round 3 »). Each was fixed tests first: the first
finding's tests (unit, property, golden, DB) and the third's failed on 6722cfe; the second's text guard failed on
6722cfe's texts; the survivors' tests (the fourth and fifth) kill their mutants. Each fix's mutant was planted and
killed.

- **A payment is never read inside any rise of its file** (new:bank-return-of-another-payment-between-value-and-booking,
  medium). Round 2 bounded the earlier reading by nettings taken back only. Another payment's allocation taken back by
  a bank return between the payment's day E and its booking date B collides the same way: read at E, the payment found
  F-A partly paid by the other payment, left the rest unused or to F-B, and F-A owed the other payment's share again
  from its return. Finding's file (F-A 1 000,00 € due 05-01, F-B 500,00 € due 09-30, 3 × the legal rate; Q 300,00 € on
  05-20 returned 06-10; P 1 300,00 € booked 06-15, valued 06-05): 304,69 € against 248,32 € at 08-31.
  - A **rise** is a day from which the file owes again, or owes more, what the payment read earlier would have left
    unpaid (`facts.RISES`):
    - a netting taken back (round 2; the reservation puts the payment inside it from any earlier day);
    - another bank payment's allocation taken back by a bank return (`return:`), or a direct payment taken back, when
      the replay reads that cash BEFORE the payment (its key (day, order, id), the day clamped to our start): cash
      read after the payment takes only what it left, and gives back only that (Q booked 06-08 and returned 06-10:
      247,32 € read at E against 249,37 € at B, unchanged);
    - a delta raising an item: a correction, the reversal of a credit (a raise on 06-10: 549,29 € against 550,66 €;
      a credit of 05-20 reversed 06-10: 247,05 € against 248,13 €).
  - `facts.read_day(booking, value, rises, start=, key=, until=)` reads the payment at the latest rise it is inside,
    again until none is left; no rise on or after the payment's own return (`until`) moves it (its own return can give
    back other lines than at its booking date: round 4, §9). `facts.read_days` settles a file's bank payments in the
    order of their returns (never: last): a payment's day depends only on payments taken back before its own return,
    so one pass settles the rises (round 4 repeats it while a payment is held at its booking date), and the result
    does not depend on the order given. `facts.rises_of` gives the nettings', direct payments' and deltas' rises.
  - `engine_db.cash_days` builds the readings (its `allocation_day` is gone; `cash_order` gives the replay's order of
    an entry) and the deltas as `_Batch._ledger` maps them (`_delta_lines`); the harness does the same for golden cases.
  - The card names the three new causes: « retenu au 10/06/2026, date du retour d'un autre paiement du dossier »,
    « retenu au 10/06/2026, date d'annulation d'un paiement direct au client du dossier », « retenu au 10/06/2026, date
    d'une correction qui augmente le dû du dossier »; a vitest reads `facts.RISES` and fails on a cause the card does
    not name.
  - A loan's instalment falling due between E and B is a rise too (`replay._not_yet_due`: 18 021,97 € at E against
    17 096,62 € at B on a probe). The engine's loader reads no schedule yet, so the harness refuses a value date on a
    file with one (M3b-3 lifts it when the loader reads schedules, with the instalments as rises).
  - New golden `b2b_invoice/payment-returned-between-value-and-booking`: 247,24 € (exact fractions in its header);
    12-31: 292,33 € against 293,43 €. A Hypothesis property replays files with another payment, a direct payment or a
    credit taken back, or an item raised, on any day, against an independent oracle of the day read. DB tests: the
    golden case through the database (a camt return auto-linked), a direct payment reversed, an adjustment raising an
    item.
- **The rounding excess has no stated bound** (new:rounding-excess-beyond-one-cent, medium). Each payment read earlier
  may add its own cents: F-A 246,58 €, P0 45,00 € on 05-10, P1 0,28 € booked 05-15 valued 05-13, P2 0,77 € booked
  05-26 valued 05-25: 242,89 € against 242,87 € through 06-16; with P3 1,09 € (06-10, valued 06-07) and P4 1,43 €
  (06-17, valued 06-15), 241,26 € against 241,23 € through 07-03 (both hand-checked in exact fractions, line by line).
  Every text now says « but for rounding » without a figure; a test pins both files and a guard rejects the round-2
  wording in the texts that carried it.
- **The harness's cash `order` is one to nine ASCII digits** (new:harness-order-non-ascii-digits, low): `str.isdigit`
  took « ² » and Arabic-Indic digits. Survivors (new:survivor-v11-v19-harness-order, low): ten digits is refused (V11);
  a row without an order sorts before order 0 whatever the ids (V19).
- **The card's notes come by the day read** (new:survivor-v17-note-order, low): a unit test of `_Batch._dated` with two
  payments read earlier, allocated in one order and read in the other.
- No migration, no new SQL read: the loader reads the reversals and deltas from the entries it already loads.
  The 50k nightly: 28.9 s (budget 300 s; `docs/benchmarks/engine.md`).

## 9. As built: review round 4 (2026-12-13)

One medium and one low (ADR-0015 « M3b-1 follow-up review round 4 »). Fixed tests first: the first finding's tests
(unit, loader, golden, harness, the round-3 property, a new property, DB) failed on 3239aee; the survivors' tests (the
second) pin code that was right and kill their mutants. Each fix's mutant was planted and killed.

- **A payment is read at its booking date when a return would give back other lines than there**
  (new:return-after-booking-reorders-earlier-reading, medium). Read at its value date E, a payment P comes before cash
  the booking date B counts before it, or cash read between E and B: P takes other lines than at B (an item not due yet
  bears no €40), and that cash takes what P leaves. Nothing claims more while every piece of cash stays; a return gives
  back the lines its cash took, so it can:
  - P's own bank return, while cash read after P and before that return is still counted. Finding's file (F-901
    1 000,00 € due 05-01, F-902 1 000,00 € due 09-30; Q 1 000,00 € on 06-10; P 1 000,00 € booked 06-15, valued 06-05,
    taken back 06-20): read at E, P pays F-901 with its €40, Q pays F-902, and P's return leaves F-901 owing again
    while B leaves it paid by Q — 1 069,23 € against 1 049,56 € at 09-30 (12-31: 1 130,01 € against 1 111,13 €).
  - The return, after B, of cash B counts before P. Finding's file (F-1 1 315,75 € due 06-17, F-0 822,74 € due 07-17,
    F-2 540,89 € due 10-10; C 959,51 € on 05-04 taken back 06-10; P 1 218,38 € booked 05-17, valued 05-01): read at E,
    P pays F-1 and leaves C F-0 and F-2, which C's return gives back, both falling due unpaid — 1 557,03 € against
    1 523,43 € (12-31: 1 626,07 € against 1 592,56 €).
  - The return, by B, of cash B counts before P while other such cash comes after it at the booking dates (found by
    the search below, not by the review). File (F-A 1 000,00 € due 05-01, F-B 1 000,00 € due 09-30; Y 600,00 € on
    06-10 taken back 06-15; X 300,00 € on 06-12; P 400,00 € booked 06-20, valued 06-05): at the booking dates Y's
    return leaves F-A's first lines owing and P pays them again, X's lines stay on F-A; read at E, P pays F-A's first
    lines, Y the next, X the last of F-A and part of F-B, and Y's return leaves a hole between P's lines and X's —
    F-A owing while X keeps F-B's: 1 362,43 € against 1 357,46 € (12-31: 1 430,28 € against 1 425,29 €). With X
    before Y at the booking dates X keeps the same lines either way; with Y the only such cash, P pays its lines again
    at B as it would have at E.
  - `facts.read_days(readings, rises, start=, cash=)`: after the rises settle, a reading not « désimputée » whose
    replay key K(P) (its day read, clamped to our start; its order; its id) is before its key at B (K°) is **held** at
    B (`facts.HELD`) when some other cash X — another reading not « désimputée », or a direct payment of `cash`;
    never a netting, whose lines are kept from its date (OQ-68) — is read after it (K(P) < K(X)) and:
    - `own_return`: P is taken back on r, X is read before r and still counted then (X's return after r, or never);
    - `overtakes_returned`: X comes before P at the booking dates (K°(X) < K°(P)) and is taken back, after B (never
      before our start), or by B while another such cash comes after X at the booking dates (K°(X) < K°(X') < K°(P),
      X' read after P too).
    `own_return` is named when both hold. A held payment moves the others' keys, so the readings settle again until
    none more is held (each round holds one more; the answer does not depend on the order given). Random searches
    outside Hypothesis (several payments read earlier, direct payments, corrections, any cash taken back on any day or
    never; and files built around a payment valued earlier with cash booked between its two dates): on 3239aee up to
    1,54 € and 40,98 € more; with `overtakes_returned` only after B (as first built in this round) up to 3,78 € and
    39,31 €; with the rule as built, not a cent over 7 973 files the booking dates allocate in full. A rule holding
    only on the second condition left 1,15 €: P read at E took principal before an item's due date, later cash took
    its €40, then P's return gave back principal — hence the first condition reads any cash after P live at its
    return. The rule holds more than it must in one shape (X' read after X's return, which then refills X's hole in
    both readings): held at its booking date, the payment claims what the ledger's date claims.
  - `Reading.undone`: the loader marks an allocation « désimputée » (`unalloc:`); it takes nothing a return could give
    back. The loader and the harness pass the file's direct payments (`cash=`).
  - The note: every payment whose booking date is later than both its value date and our start is noted, whatever
    the day read — its booking date included, with why (a rise on B, or a held cause). Before, a payment read at B bore
    no note; the card would have said nothing of a value date it did not use. The card words the two causes:
    « retenu au 15/06/2026, sa date de comptabilisation (retourné par la banque, alors qu'un autre paiement du dossier
    ou un paiement direct au client, compté après lui et avant ce retour, le restait) » and « retenu au 15/06/2026, sa
    date de comptabilisation (compté plus tôt, il passerait avant un autre paiement du dossier ou un paiement direct au
    client compté avant lui à cette date, puis retourné ou annulé) »; a vitest reads `facts.HELD` and fails
    on a cause the card does not word.
  - New goldens `b2b_invoice/returned-payment-read-at-booking` (1 049,56 €),
    `b2b_invoice/payment-ahead-of-cash-returned-after-booking` (1 523,43 €) and
    `b2b_invoice/payment-ahead-of-cash-returned-before-booking` (1 357,46 €), exact fractions in their headers; 39
    cases. Tests: unit (twelve positions of Q's and P's returns, five of Y's and X's, a direct payment, a netting, a
    désimputée payment, the chain), the loader (both causes, a désimputée allocation, a direct payment; round 2's
    « a direct payment taken back between the two dates never moves the payment » now holds it at B when another
    direct payment comes after it), harness (the three files at 09-30 and 12-31, both readings), the round-3 property
    (P now taken back too, its oracle holding P at B), a new property (two to five pieces of cash, the first valued
    earlier, the second mostly booked between its two dates), DB (the three goldens through the database, camt
    returns auto-linked), vitest.
  - The domain: the ledger allocates each payment in full at its booking date, so the new property draws files the
    booking dates allocate in full. A correction dated after a payment that lowers the file below it leaves part of it
    unallocated (an overpayment): there the earlier date is not bounded — one invoice of 1 000,00 € due 05-01,
    600,00 € booked 07-15 and valued 07-11, lowered by 500,00 € on 07-17: 0,68 € against 0,23 € (500,00 € owing six
    days instead of two), 44,82 € unallocated against 43,92 €
    (`test_an_overpayment_is_outside_what_the_earlier_date_bounds`). It predates this round (no return in it);
    written in CALCULATION_RULES and asked of the founder.
  - The texts that said « a rise on or after the payment's own return changes nothing » and « claims no more but for
    rounding » without this rule are corrected (CALCULATION_RULES §2 « Payment date », COMPLIANCE OQ-62, design §19,
    ADR-0015, this plan §8, PROGRESS, `facts.read_day`).
- **Survivors V3, V9, V10, V14, V18, V20, V21** (new:survivors-v3-v9-v10-v14-v18-v20-v21, low): each has a killing
  test — the `payment_returned` rise keyed by the reading's day unclamped (V3) or the clamp dropped (V21): our start
  06-01, P (order 1) and Q (order 2, taken back 06-12) both counted from 06-01, P stays first; the loader dropping
  « posted before the payment's first return » (V9): an allocation posted after it keeps its booking date; any
  reversal read as a bank return (V10): a désimputée allocation is no return; the loader (V14) or the harness (V18)
  not passing our start: a direct payment of 04-10 (order 2) taken back 06-10 is counted from our start after P
  (order 1), no rise of P's; and the harness passing our start to the rises but not to the readings (V18b): our start
  06-01 on invoices opened before it, Q (order 2, valued 05-20, taken back 06-12) and P (order 1, valued 05-25) are
  both counted from 06-01, P first; the schedule guard reading the first row only (V20): a value date on the second
  row is refused.
- Mutants: 33 planted (each condition of the held rule dropped, loosened or reversed, its priority, the cash it
  counts, a single settle, a held reading's day and rise, the loader's and the harness's `cash` and `undone`, the
  note's rule, and V3 to V21), 32 killed. The survivor, the note's `r.undone` test dropped, is equivalent: the loader
  gives a désimputée allocation its own read day as return day, which `back_on <= day` already skips.
- No migration, no new SQL read: the loader passes the entries it already loads.

## 10. As built: review round 5 (2026-12-13)

Two mediums and two lows, the round-4 verifier's open verdicts (ADR-0015 « M3b-1 follow-up review round 5 »), and an
orchestrator directive: stop patching shapes, make the bound hold by construction. Tests first: the new and changed
goldens fail on b53d41d (8 of 40: the new one, the two whose figures change, five whose card notes are now pinned), the
card's new note fails on b53d41d's card, and b53d41d's netting property fails on the mid-history example; then the
code; each fix's mutant re-planted and killed.

- **The design, by construction** (new:return-after-booking-reorders-earlier-reading, medium). Founder question 25
  counts a bank payment from the earlier of its booking and value dates on the premise that the earlier date « claims
  less ». Rounds 1 to 4 bounded it one shape at a time (a netting, another payment or a direct payment taken back, a
  correction raising an item, a return giving back other lines) and each verification found another; round 4's
  verifier: C counted before P in both readings and taken back after P's booking date — 50 528,24 € against
  50 526,25 € at 12-31, a tie-heavy search 8 cents. Now:
  - `Replay.daily` (`replay(…, daily=True)`): the file's total claim on each day from our servicing start to
    `through`, filled in the replay's own loop — between two breakpoints nothing moves but the open segments'
    interest, `round(exact[a, D)) - credited` (the timeline's rule: a total never depends on when it is read). Checked
    against a replay through each day (`test_the_daily_claims_are_the_replays_through_each_day`, every seventh day and
    every event day of the round-4 file, both readings; a property over tie-heavy files).
  - `engine_db.cash_days` gives the booking-date reading (every allocation at its ledger date) and, per allocation the
    ledger dated at its payment's booking date, posted before the payment's first bank return of an allocation, not
    désimputée, whose value date comes first from our start (`value_dates.earlier`), that value date; `Loaded.earlier`
    is the facts with those allocations moved, `Loaded.moved` one `value_dates.Earlier` per payment. The harness gives
    the same (`Case.earlier`, `Case.moved`; a cash row's `date` is its booking date).
  - `value_dates.choose(booked, earlier, moved, run)`: no earlier reading, one replay; else both replayed with
    `daily`, and the earlier-date reading is used only if `first_over` finds no day it claims more, to the cent; else
    the booking-date reading, with one note `payment_booking_date` (the first such day; « count:earlier:booked:currency
    »). With the earlier-date reading, one note `payment_value_date` per payment (« booking:value:cause », cause
    `value` or `start`), by the day counted. A file blocked as a whole: the booking dates, no note. The job
    (`jobs.engine._replay`) and the harness (`golden.replay_case`) call it; the notes follow the replay's own.
  - The card words the new note once for the file: « paiement compté à sa date de comptabilisation, pas à sa date de
    valeur antérieure : à sa date de valeur, le montant réclamé serait plus élevé le 21/05/2026 (52 056,60 € au lieu de
    52 056,59 €), à vérifier (question ouverte OQ-62). » (plural for several payments; no figures it cannot read).
  - The deviation from question 25's literal rule (booking dates where the earlier date would claim more) is in
    PROGRESS « Decisions » and the ADR.
- **What was removed, and why the fallback covers it.** With the bound by construction the rules of rounds 1 to 4 that
  moved or held a payment add code, not safety; any code kept would need every non-equivalent mutant killed (the
  round-4 verifier's X2, X4, X5, X9, X14, X18 survived in it). Removed: `facts.read_day`, `read_days`, `_settle`,
  `_held`, `Rise`, `RISES`, `HELD`, `CashKey`, `Reading` (and `Reading.undone`), `rises_of`, `engine_db._delta_lines`,
  `engine_db.Earlier` (now `value_dates.Earlier`), the harness's `_read_days` and its schedule guard, the card's seven
  causes. What each did, and its file now:
  - `netting_returned` (round 2): a payment read inside a netting taken back by its booking date moved to the
    netting's return — golden `netting-returned-between-value-and-booking`: the value date claims more from 07-24
    (51,12 € at 08-31 against 49,39 €): read at the booking dates, 49,39 € (round 2: 48,74 €).
  - `payment_returned`, `direct_payment_returned`, `raised` (round 3): the same for another payment's bank return, a
    direct payment's return, a correction raising an item — golden `payment-returned-between-value-and-booking`
    (304,69 € against 248,32 €, more from 06-15): 248,32 € (round 3: 247,24 €); the direct payment and the raise
    (552,82 € against 550,66 €) read at the booking dates too (`test_another_cash_taken_back_is_weighed_by_the_comparison`,
    `test_a_correction_raising_an_item_is_weighed_by_the_comparison`, DB tests).
  - `own_return`, `overtakes_returned` (round 4) and `Reading.undone`: a payment held at its booking date when a return
    would give back other lines — goldens `returned-payment-read-at-booking`, `payment-ahead-of-cash-returned-after-
    booking`, `payment-ahead-of-cash-returned-before-booking`: the value date claims more from 06-26, 07-18, 07-05, read
    at the booking dates, figures unchanged; `undone` kept a désimputée allocation out of « cash after it »: a
    désimputée allocation is now never moved (it takes nothing either way).
  - the schedule guard (round 3): an instalment falling due between the two dates (18 021,97 € against 17 096,62 €)
    now reads the file at its booking dates (`test_an_instalment_falling_due_between_the_two_dates_…`).
  - the rounding cents (round 3: 242,89 € against 242,87 €, 241,26 € against 241,23 €): read at the booking dates.
  - Evidence on aggregate, not a bound (`fu5/evidence.py`, outside the repository; review round 6 corrected this
    sentence, which said the simpler rule « loses nothing a debtor should keep »: on 81 files it claimed more): on
    1 849 random files with a payment read earlier (four generators: plain, tie-heavy, nettings, late
    corrections; seed 11, 600 drawn each), the earlier dates with the comparison claimed less than round 4's rules with
    the same comparison on 534 files (9 112,44 € in all) and more on 81 (405,15 €) — round 4's rules held payments at
    their booking dates where the earlier date claimed no more; and round 4's rules alone claimed more than the booking
    dates on some day on 23 of those files.
- **Money left unallocated** (new:overpayment-earlier-date-gap-understated, medium). Question 26 said « a few cents »:
  the gap is the interest on the principal a later correction takes away, over the days between the two dates —
  unbounded (100 000,00 € due 05-01, 60 000,00 € booked 07-31 valued 07-01, lowered by 50 000,00 € on 08-05: 395,55 €
  against 56,51 € at 08-31, +339,04 € = 50 000,00 € × 8,25 % × 30/365, with 678,08 € more left to refund). Such a file
  now claims more on 07-31 (50 339,04 € against 50 000,00 €) and is read at its booking dates
  (`test_an_overpayment_is_read_at_its_booking_dates`). The comparison takes the claim alone: the money a reading leaves
  unallocated is refunded to the payer (M2b), never set against the claim on the card, so netting it would let the
  claim shown exceed the booking dates' (by 339,04 € here). A policy choice questions 25 and 26 do not settle:
  founder question 27, default the claim alone (round 5: never more than the booking dates on any day; round 6, §11:
  on the calculation date), built.
- **The netting property's filter** (new:netting-property-filter-misses-mid-history-overdraw, low): `_ledger_allows`
  read the booking-date reading's balances on `as_of` only; it now refuses a history whose invoice principal is below
  zero at the end of ANY day (`_lowest`: openings, corrections, every piece of cash's principal lines on its day and
  back on its return). The finding's seed does not reproduce here (the same Hypothesis version draws other files at
  it); the shape is pinned by `test_the_ledger_refuses_a_netting_that_takes_an_item_below_zero_before_as_of` (N 36,60 €
  on P's booking day, posted after P, taken back 07-07: F-0 at -36,60 € from 06-15; round 4's property failed on it,
  19 124 > 19 117 + 1). The properties pass at 3 000 examples with random seeds (§10 runs).
- **Survivors X2, X4, X5, X9, X14, X18** (low): the code they survived in is removed (above). X14 was the note's skip
  of a payment held at its booking date and returned that day; the note now names each payment the earlier-date
  reading moves, which a bank return (on or after the booking date) never empties.
- **The seed-43955 case**: the round-4 verifier's tie-heavy search file was not kept with the finding (its script was
  removed). Its mechanism is the round-4 counterexample's, pinned as golden `cash-counted-first-returned-after-booking`
  (hand-checked in exact fractions in its header: 50 526,25 € read, 50 528,24 € at the value date, first over on 05-21
  by one cent, 52 056,60 € against 52 056,59 €); the tie-heavy property (`_returned_files(ties=True)`) searches its
  shape on every run.
- **Not a finding, recorded for M3c-1** (round 4's verifier): a netting dated on the day a payment is counted at its
  value date, applied after it that day, is not reserved from it (`replay._future_low` counts later dates only), so
  the harness can show an item below zero. Unreachable on the database path while ledger allocations take principal
  only; reachable once M3c-1 posts accruals — a precondition of M3c-1 (docs/PROGRESS.md « Next »).
- **Performance**: two replays only for a file with a payment moved (`Loaded.earlier`); `daily` is filled only then.
  The 50k nightly values 250 of its 500 paid files' payments earlier: timings in the runs below and
  docs/benchmarks/engine.md. No new SQL read, no migration.
- **Mutants** (each planted in a copy of the tree, the pure tests run, then restored): `first_over` with `>=`, naming
  the last day over, or the last day only compared; the booking-date reading replayed without `daily`; a blocked file
  compared; the notes unsorted, counted as one, dated at the value date, without the currency; `earlier` with `>`,
  every cause `value`, its day unclamped, our start ignored; one reading replayed with `daily`; an earlier reading
  without a payment accepted; `Replay.daily` with one day too many per interval, without the open segments' interest,
  with what they credited counted twice, from before our start, never filled; `cash_days` moving a désimputée
  allocation, ignoring the first return, moving an allocation not dated at the booking date, reading any reversal key
  as a return, giving the clamped day; the harness ignoring our start or never moving a payment; the golden runner and
  the job replaying one reading; on the card (vitest) the plural from one payment, figures without their currency or
  their amounts, our start or an unknown cause worded as the value date, the new code unlisted, the figures swapped,
  the day dropped. 37 planted, 37 killed: three were first killed late or not at all — the note dated at the value
  date (V14), an allocation not dated at the booking date moved (E3), `daily` counted from before our start (R3, a
  property only) — and each now has a unit test that kills it (`test_a_payment_counted_from_our_start_is_noted_at_our_
  start`, `test_an_allocation_dated_after_the_booking_keeps_its_ledger_date`, `test_the_daily_claims_start_at_our_
  start_after_pre_cut_off_days`).
- **Runs (review round 5):** fresh `supabase db reset` and `supabase test db` (63 files, 3 755 tests, PASS, on stack B); types gen, no diff; the db
  job's integration step as ci.yml runs it (438 passed, 1 skipped); ruff, ruff format, mypy clean; pytest unit with CI=true and an
  empty Hypothesis directory: 2 172 passed, 7 xfailed, 1 failed, `test_vat_pack_review_tripwire` (by design: the VAT
  review is pending); the value-date properties at 3 000 examples with random seeds (1294394871, 1748630958,
  2777214569, 315030036, 4183419630): all pass; the finding's seed passes; golden run (40 cases, 0 gaps) and golden
  check --base origin/main; rule_packs check; make rates and make rule-packs leave the migrations unchanged; make eval
  (182/182, reconciliation 96.00 %, 0 wrong); web eslint, tsc, vitest (811 passed); E2E file-calculation desktop and
  mobile on stack A (6 passed; no page changed: `calc-cards.tsx` is unchanged, the new note's copy is pinned by vitest
  and reaches the summary in the DB tests); the 50k nightly 28.3 s (budget 300 s; second 28.3 s; 242 valued payments
  noted, each allocated, each read at its value date; no new SQL read, so no new EXPLAIN);
  scripts/check-migration-order.sh origin/main.

## 11. As built: review round 6 (2026-12-14)

One medium and four lows, the round-5 verifier's verdicts (ADR-0015 « M3b-1 follow-up review round 6 »), all fixed,
nothing left open. Tests first: on 0e11669's code the new and changed goldens fail (7 of 41: the new one, six whose
note is now dated on the calculation date), 3 card vitests fail (the booking-date note's words, our start, the docs'
quote of them), the new unit and property tests and the DB tests fail; then the code; each fix's mutant re-planted and
killed.

- **The readings compared on the calculation date** (new:booking-fallback-claims-more-today-than-the-earlier-date,
  medium). Round 5 read a file at its booking dates as soon as the earlier dates claimed more on one day since our
  start, so on the calculation date the file could show more than question 25's default claims there. Golden
  `b2b_invoice/earlier-dates-claim-more-before-the-calculation-date` (round 3's file with F-C, 100,00 € due 10-15,
  hand-checked in exact fractions in its header): the earlier dates claim more from 07-14 (348,35 € against 348,32 €:
  F-A's 0,75 € of penalty from 07-01, 2746887/36500 = 75,25…, while F-B and F-C are not due) to 09-30, and less from
  10-01, when F-B, which P paid before it fell due in that reading, owes no €40 and no penalty: 398,99 € against
  435,15 € on 12-31 — round 5 showed 435,15 €. Now:
  - `value_dates.compare(earlier, booked)`: the two replays' total claims on their `through`; None when the earlier
    one is no higher, else `Over(through, earlier, booked)`; two readings of other dates or computability refused.
  - `value_dates.choose(booked, earlier, moved, run)` with `run(facts)` (no `daily`): the earlier-date reading when
    `compare` gives None (a tie included), with one `payment_value_date` note per payment; else the booking-date
    reading with one `payment_booking_date` note dated on the calculation date, « count:earlier:booked:currency:starts
    ». The job and the golden runner replay through their calculation date (today, the case's `as_of`).
  - `Replay.daily` and `first_over` are removed (nothing reads a past day's claim any more): `replay.py` is back to
    #59's but for the nettings' reservation (rounds 1 and 2).
  - The figure given is the lower of the two readings' claims on its calculation date; each day's figures come from a
    replay through that day, so the reading used can change from one day to the next (M3c-1, which posts, chooses it
    per posting date: PROGRESS « Next »).
  - Evidence (`fu6/evidence.py`, outside the repository; the round-5 verifier's generator, five modes, seed 11, 400
    files each): of 1 929 files with a payment counted earlier, round 5 read 91 at their booking dates and round 6
    reads 62; round 6 shows less on 14 files (4 398,13 € in all, 4 230,03 € at most) and more on none; every figure is
    the lower of the two readings' that day.
- **The 50k test's invariant** (new:scale-test-asserts-every-valued-payment-read-earlier, low): a cent of rounding can
  read a file at its booking dates, so `valued == allocated` was randomly red. It now asserts `valued + fallback ==
  allocated`, the second the payments the `payment_booking_date` notes count, each such note dated on its summary's
  day with the earlier date's claim the higher and no payment from our start; docstring and docs/benchmarks/engine.md
  corrected.
- **Our start named** (new:fallback-note-says-value-date-when-start-was-read, low): the detail's fifth field counts the
  payments the earlier reading counts from our servicing start; the card: « à sa date de valeur » (none), « à la date
  de reprise du dossier, postérieure à sa date de valeur » (all), « à leur date de valeur ou, si elle est postérieure,
  à la date de reprise du dossier » (some, or a count it cannot read, as round 5's rows).
- **A file in credit's figures** (new:survivor-card-negative-claim-figures, low): a vitest pins « (-12,00 € au lieu de
  -13,00 €) »-like figures; M-W4 is killed.
- **The E2E header** (new:e2e-header-says-value-date-always-lowers-charges, low): it no longer says the value date
  always lowers the charges; `test_no_text_states_round_5_s_comparison_on_every_day` guards the texts that state
  today's rule (CALCULATION_RULES, COMPLIANCE, design, the engine's modules, the 50k test, benchmarks, card.ts, the
  E2E spec) against round 5's every-day wording and « charges the lower ».
- **Corrected on the way:** §10's « the simpler rule loses nothing a debtor should keep » (its own figures showed 81
  files at 405,15 € more), and the texts that said the comparison runs on every day.
- **Mutants** (each planted in the worktree, the pure tests or the card's vitest run with `-x`, then restored): on
  `value_dates` a tie read at the booking dates, the comparison reversed, the note's claims swapped, readings of other
  dates or computability compared, `starts` counting value causes, the detail without `starts`, one payment always,
  the earlier reading replayed before the blocked check, always the booking dates, the notes unsorted, the note dated
  on our start; the golden runner and the job replaying one reading; the earlier reading replayed through another
  day; on the card our start's count worded as none, any count worded as our start, our start never named, negative
  amounts refused (M-W4), round 5's date wording, the singular possessive always, a missing count read as none, the
  mixed wording for one payment. 23 planted, 23 killed.
- **Runs (review round 6):** tests first on 0e11669's code — its golden runner (7 of 41 cases in gap), its engine
  under the new pure tests (68 failed, 168 passed: unit, harness, summary rows, properties, text guards), its card
  under the new vitests (3 failed), its engine under the changed and new DB tests on stack B (8 of 8 failed); then fresh
  `supabase db reset` and `supabase test db` on stack B (63 files, 3 755 tests, PASS); types gen, no diff; the db job's
  integration step as ci.yml runs it (440 passed); ruff, ruff format, mypy clean; pytest unit with CI=true and an empty
  Hypothesis directory: 2 197 passed, 7 xfailed, 1 failed, `test_vat_pack_review_tripwire` (by design: the VAT review
  is pending); the five value-date properties at 3 000 examples with random seeds (3207348879, 3642237760,
  1073696053, 2529173080, 4005228593): all pass; golden run (41 cases, 0 gaps) and golden check --base origin/main;
  rule_packs check; make rates and make rule-packs leave the migrations unchanged; make eval (182/182, reconciliation
  96.00 %, 0 wrong); web eslint, tsc, vitest (813 passed); E2E file-calculation desktop and mobile on stack A (6
  passed; no page changed visibly: the booking-date note appears in no E2E, its copy pinned by vitest; the regenerated
  screenshots restored); the 50k nightly on two fresh resets, 31.1 s and 34.2 s (budget 300 s; second nightlies 29.2 s
  and 35.2 s; 242 and 237 valued payments noted, each allocated, all read at their value dates those days; no new SQL
  read, so no new EXPLAIN); scripts/check-migration-order.sh origin/main.

## 12. As built: review round 7 (2026-12-14)

One medium and three lows, the round-6 verifier's verdicts (ADR-0015 « M3b-1 follow-up review round 7 »), all fixed,
nothing left open. No engine, card or SQL code changes: one PROGRESS sentence, and tests that kill three surviving
mutants. Each finding checked first: the PROGRESS sentence against `test_an_overpayment_is_read_at_its_booking_dates`
(remainders 798 987 at the booking date, 866 795 at the value date); V6, V15 and C5 planted on d861b98 and seen
surviving the pure tests and the card's vitest.

- **Question 27 (a)'s direction** (new:q27-refund-direction-inverted, medium). Round 6's sentence inverted it (the
  booking dates said to leave the larger part to refund, beside « question 26: 678,08 € less »). Read at its booking
  date, a payment pays more days of penalties, so less of it stays unallocated: in question 26's file 7 989,87 €
  against 8 667,95 € at the value date. Now « less of the payment may stay to refund »; option (b) and ADR-0015 already
  said so.
  `test_no_text_says_the_booking_dates_leave_more_to_refund` refuses the old direction in the texts that state the
  rule (it fails on d861b98's PROGRESS).
- **The booking-date note's currency** (new:survivor-booking-note-currency, low). `accounts.currency` accepts any ISO
  code and the engine computes a non-EUR file (only a fixed-EUR charge is blocked), so the note carries the file's
  currency. `test_the_booking_date_note_names_the_file_s_currency` (USD, CHF, EUR through `value_dates.choose`) and
  `test_a_usd_file_s_booking_date_note_is_in_usd` (the verifier's probe startcause-usd: F-1 100 000,00 USD due 04-01,
  our start 04-20, lowered by 50 000,00 on 05-05; P, 60 000,00, booked 04-30, valued 04-10; late penalties only).
  Hand-checked in exact fractions (minor units, half-up per line): at the booking date P pays 1572000/73 = 21 534,24… →
  215,34 of penalty and 50 000,00 of principal, then 393000/73 = 5 383,56… → 53,84 (five days on 50 000,00 at 7,86 %);
  from our start, 1179000/73 = 16 150,68… → 161,51 (fifteen days): « 1:16151:5384:USD:1 ». V6 (« EUR » for the file's
  currency) fails both.
- **Two payments counted earlier through the job** (new:survivor-job-drops-moved-payments, low).
  `test_the_job_notes_every_payment_counted_at_its_value_date`: flat-indemnity-per-invoice with P-C valued 05-29, paid
  before F-C's due date either way; 596,24 € at the earlier dates against 598,33 € at the booking dates (F-A 9,48 € of
  penalty, 69168/73; 49,48 € left; 3889128/228125 → 0,17 and 122463/3650 → 0,34); two value-date notes.
  `test_the_job_s_booking_date_note_counts_every_payment_counted_earlier`: payment-returned-between-value-and-booking
  with Q valued 05-19: at the earlier dates 26724/73 → 3,66 (05-02 → 05-19), 248419623/912500 → 2,72 (05-19 → 06-05),
  after Q's return 105778701/912500 → 1,16 and 25800621/73000 → 3,53: 256,34 + 40,00 + 3,66 + 1,16 + 3,53 = 304,69 €
  against 248,32 €; the note « 2:30469:24832:EUR:0 ». A DB test,
  `test_the_summary_notes_each_payment_read_at_its_value_date`, boards the first file with P-C valued 05-29 and checks
  the loader moves both payments and the summary notes both. V15 (`loaded.moved[:1]`) and `loaded.moved[-1:]` fail
  the pure tests; V15 fails the DB test.
- **The card's booking-date figures guard** (new:survivor-card-booked-figure-guard, low). The vitest of unreadable
  figures gains « 1:2:x:EUR:0 », « 1:2::EUR:0 » and « 1:2:1.5:EUR:0 »: no « au lieu de ». C5 (the booked amount not
  checked) prints « (0,02 € au lieu de –) » and fails.
- **Not changed:** COMPLIANCE (OQ-62 states no direction of the refund) and CALCULATION_RULES (§2 already says 678,08 €
  more is left to refund at the value date); no engine, card or SQL code.
- **Runs (review round 7):** the refund guard fails on d861b98's PROGRESS; each survivor's new tests fail under its
  mutant (V6: 3 pure tests; V15 and `moved[-1:]`: 2 pure tests, and V15 the DB test, planted in a mirror of the worktree
  on stack B; C5: card.test.ts) and pass on the code. Then on stack B a fresh `supabase db reset` and `supabase test db`
  (63 files, 3 755 tests, PASS); types gen, no diff; the db job's integration step as ci.yml runs it (441 passed); ruff,
  ruff format, mypy clean; pytest unit with CI=true and an empty Hypothesis directory: 2 212 passed, 7 xfailed, 1
  failed, `test_vat_pack_review_tripwire` (by design: the VAT review is pending); the five value-date properties at
  3 000 examples with random seeds (1008188540, 2999713246, 892222933): all pass; golden run (41 cases, 0 gaps) and
  golden check --base origin/main; rule_packs check; make rates and make rule-packs leave the migrations unchanged; make
  eval (182/182, reconciliation 96.00 %, 0 wrong); web eslint, tsc, vitest (813 passed); E2E file-calculation desktop
  and mobile on stack A (6 passed; no page changed, the regenerated screenshots restored); the 50k nightly on a fresh
  reset 43.6 s (budget 300 s; second nightly 49.8 s; 240 valued payments noted, all read at their value dates; the
  machine shared with the three property runs; no new SQL read, so no new EXPLAIN); scripts/check-migration-order.sh
  origin/main.

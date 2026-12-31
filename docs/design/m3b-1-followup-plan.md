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
(As built: found, whole since review round 9, in what the card's functions print for the cases the test lists; each
quote, outer and inner, since review round 11, §16.)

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
  19 124 > 19 117 + 1). Since M3c-1 the replay reserves that netting from P, so F-0 stays at zero or above
  (`test_a_netting_of_the_booking_day_is_reserved_from_the_payment`) and the filter's row is another history, a credit taken
  back. The properties pass at 3 000 examples with random seeds (§10 runs).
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
  on or before F-C's due date either way (booked on it, valued before it); 596,24 € at the earlier dates against
  598,33 € at the booking dates (F-A 9,48 € of penalty, 69168/73; 49,48 € left; 3889128/228125 → 0,17 and
  122463/3650 → 0,34); two value-date notes.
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

## 13. As built: review round 8 (2026-12-20)

One medium and one low, the round-7 verifier's verdicts (ADR-0015 « M3b-1 follow-up review round 8 »), both fixed,
nothing left open. Texts and tests only: no engine, card or SQL change, no migration. Each finding checked first against
the code: the card formats every amount with `money()` → `formatMoneyFr` (`apps/web/src/lib/money.ts`: the euro sign
for EUR, else the ISO code), so the verifier's USD file reads « (161,51 USD au lieu de 53,84 USD) »; the golden
flat-indemnity-per-invoice books P-C on 2026-06-01, F-C's due date.

- **The USD note's quote** (new:usd-note-quoted-as-dollar-sign, medium). PROGRESS (round 7's entry) and the docstring
  of `test_a_usd_file_s_booking_date_note_is_in_usd` quoted the note with « $US », which the card never prints. Both
  now read « 161,51 USD au lieu de 53,84 USD » (figures from round 7's hand check: 1179000/73 = 16 150,68… → 161,51 and
  393000/73 = 5 383,56… → 53,84). card.test.ts pins the full USD note, and a guard in « the docs quote the card's own
  words » reads each quote with « au lieu de » (from its opening guillemet and a space to a space and the first
  closing guillemet; §15 reads one without inner spaces, §16 an outer quote whole) in PROGRESS, CALCULATION_RULES, COMPLIANCE, the design
  (m3-calculation.md), ADR-0015, the value-date and summary integration tests and the E2E spec, and requires each in
  the card's output (spaces aside: the card's no-break spaces are spaces in the docs; anywhere in it: §14 requires its
  figures whole); in this plan, whose « As built » keeps earlier rounds' wording and mutants' outputs, it checks the
  currency only (« € » or three capitals). It fails on 5d3b420 (PROGRESS's quote; the docstring's once PROGRESS is
  fixed).
- **P-C's due date** (new:pc-paid-before-due-date-wording, low). §12 said P-C was « paid before F-C's due date
  either way », the docstring of `test_the_job_notes_every_payment_counted_at_its_value_date` « paid before its due
  date either way »; booked on that due date it is paid on it at the booking dates, before it only at its value date
  (05-29). Now « on or before ». The figures stand (penalties and the €40 run from the day after the due date: 596,24 €
  and 598,33 €, as hand-checked in round 7). `test_no_text_says_p_c_is_paid_before_f_c_s_due_date_in_both_readings`
  (§16: renamed `test_no_listed_text_matches_the_p_c_pattern_outside_a_quote`) refuses the old phrase in the texts that
  state the rule and in both test files (it fails on 5d3b420's plan and docstring); the job test pins the fixture's
  dates (P-C's booking date is F-C's due date).
- **Mutants re-planted, each killed:** PROGRESS back to « $US » and the docstring back to « $US » (the quote guard);
  `formatMoneyFr` printing « $US » for USD (the USD pin and the guard); a « $US » quote in this plan (the currency
  check); §12's and the docstring's old phrase (the text guard); P-C booked on 05-31 in the golden (the job test's pin).
- **Not changed:** COMPLIANCE and CALCULATION_RULES (neither quotes the note's figures nor describes P-C); no engine,
  card or SQL code.
- **Runs (review round 8):** the quote guard fails on 5d3b420's PROGRESS (then on its docstring) and the text guard on
  5d3b420's plan and docstring; both pass on the fix. Then on stack B a fresh `supabase db reset` and `supabase test db`
  (63 files, 3 755 tests, PASS); types gen, no diff; the db job's integration step as ci.yml runs it (440 passed, 1
  skipped: `test_a_run_refused_for_the_date_alone_is_validated_again_the_next_morning[private.paris_today()]` skips, as
  written, on a day that is not a business day, Sunday 2026-12-20); ruff, ruff format, mypy clean; pytest unit with
  CI=true and an empty Hypothesis directory: 2 223 passed, 7 xfailed, 1 failed, `test_vat_pack_review_tripwire` (by
  design: the VAT review is pending); the five value-date properties at 3 000 examples with random seeds (3103804925,
  1181698468, 4025385307): all pass; golden run (41 cases, 0 gaps) and golden check --base origin/main; rule_packs
  check; make rates and make rule-packs leave the migrations unchanged; make eval (182/182, reconciliation 96.00 %, 0
  wrong); web eslint, tsc, vitest (814 passed); no page changed, so no spec of its own: the full E2E suite on stack A on
  a fresh reset, 85 passed (three earlier full runs, with the machine shared by other agents' runs, each had one or two
  of the specs this slice does not touch time out on a wait for the queue worker — payments-debits, funds-own-credits,
  client-events — and each of those passed on a fresh-reset rerun; switch-on passed on its own), the regenerated
  screenshots restored; the 50k nightly on a fresh reset 29.8 s (budget 300 s; second nightly 27.1 s; 236 valued
  payments noted, all read at their value dates; no new SQL read, so no new EXPLAIN); scripts/check-migration-order.sh
  origin/main.

## 14. As built: review round 9 (2026-12-20)

Two lows, the round-8 verifier's verdicts (ADR-0015 « M3b-1 follow-up review round 9 »), both fixed, nothing left open.
Tests and texts only: no engine, card or SQL change, no migration. Each finding checked first: its mutants planted on
dfedc15 (O19, O20 and O21 in PROGRESS, O23 in ADR-0015, O22 in §12) and seen passing card.test.ts and the P-C text
guard.

- **Figures whole** (new:quote-guard-substring-passes-wrong-figure, low). Round 8's guard took a quote when
  `notes.some((s) => s.includes(q))`, so `61,51 USD au lieu de 53,84 USD` (a leading digit dropped, O19),
  `161,51 USD au lieu de 53,8` (O20) and `1,51 USD au lieu de 53,84 USD` (O23) passed. `saysWhole` finds a quote only
  where each number of the card's text — a run of digits with its sign (`-` or `−`) and the whitespace, decimal commas,
  date slashes and points between its digits — ends before the quote starts, starts after it ends, or lies inside it.
  Both quote guards use it: the lines of CALCULATION_RULES and design §13 that brief C item 3 checks, and round 8's
  « au lieu de » quotes. « finds a quote in the card's words only with its figures whole » (§16: renamed « finds a quote
  in a text only with its numbers whole ») pins six quotes found and eleven refused (O19, O20, O23, the units or the cents dropped, `161,5`, a date cut, `OQ-6`, a sign, a group,
  a cut at a group space); it fails with round 8's `includes`.
- **What the guards read** (new:round-8-guards-narrower-than-stated, low).
  (a) PROGRESS (round 8's entry) and ADR-0015 round 8 said the vitest checks every quote of the note's figures in the
  texts; it reads the quotes with « au lieu de » in eight texts (PROGRESS, CALCULATION_RULES, COMPLIANCE,
  m3-calculation.md, ADR-0015, test_engine_value_date.py, test_engine_summary_integration.py, file-calculation.spec.ts),
  and in this plan their currency only, as §13 said. Both texts now say what it reads. A new vitest, « quotes every
  amount as the app prints one, in every quote of these texts » (§16: renamed « checks each amount it reads, in every
  quote of these texts, against the printed form above »), reads each quote of the eight texts and of this plan (from
  its opening guillemet and a space to a space and the first closing guillemet; §15 and §16 read more): an amount there (a figure, then « US$ »,
  « $US », « $ », « € », euro(s) or dollar(s) in lower case, or three capitals, no letter or « $ » after it) is written
  with two decimals, then « € » or three capitals other than EUR (`money()` prints « € » for EUR, else the ISO code), or
  in whole euros in words, as a legal text writes one (D441-5's « 40 euros », quoted in COMPLIANCE and the design);
  « US$ », « $US », « $ » or « € » before a figure, never. (Round 10, §15: it read fewer currency forms than a text
  could write and took a figure glued to its unit; widened there.) `161,51 $US` against `53,84 $US` (O21) fails it; four forms accepted and twelve
  refused are pinned (`$US`, `US$`, `$`, a sign first, dollars, `EUR`, euros with cents, one decimal, no decimals, an
  ungrouped figure). Round 8's currency check of the « au lieu de » quotes now refuses `EUR` too (`money()` prints « € »
  for it).
  (b) `test_no_text_says_p_c_is_paid_before_f_c_s_due_date_in_both_readings` (§16: renamed
  `test_no_listed_text_matches_the_p_c_pattern_outside_a_quote`) read « either way » only, so O22 (§12 with
  « in both readings » in its place) passed. Its pattern now also reads « in both readings », « in either reading » and
  « at both dates », after « F-C's », « its », « the » or « its invoice's », with or without a comma; a match in a
  clause that holds « said » is not refused (round 8's entries report what a text said there; round 10, §15, found
  that the rule also let a statement through beside a « said », and narrowed it).
  `test_the_p_c_guard_reads_every_way_of_saying_both_readings` pins twelve phrases, assembled at run time so the test
  file states none; seven of them fail with round 8's pattern (§16 replaced that test).
- **Mutants re-planted, each killed:** O19, O20, O23 and two more cuts (`51 USD au lieu de 53,84 USD`,
  `161,51 USD au lieu de 53`) by the « au lieu de » guard; O21 by the amounts guard; O22 by the P-C text guard. The
  guards' own mutants: a number without its sign or without its group spaces, a quote allowed to start or to end inside
  a number, `EUR` accepted, euros with cents accepted, the sign-first check dropped (each fails the vitest cases); the
  P-C pattern back to « either way », the « said » clause widened to the whole text before the match (each fails the
  phrase test). A bare figure with neither a currency nor « au lieu de » (`161,5` alone in a quote) is read by neither
  guard; the texts say what they read.
- **Not changed:** COMPLIANCE, CALCULATION_RULES and the design (their quotes pass both guards); no engine, card or SQL
  code.
- **Runs (review round 9):** the matcher's vitest fails with round 8's `includes` and the phrase test with round 8's
  pattern (seven phrases); both pass on the fix, and the sweep above kills every mutant. Then on stack A a fresh
  `supabase db reset` and `supabase test db` (63 files, 3 755 tests): 3 failures, all in
  `046c_declarations_statement.test.sql` (tests 16, 21, 23, the known timing flake under load; the machine's load was
  about 10), and that file alone on a fresh reset at a load of about 4 passes (29 tests); types gen, no diff; the db
  job's integration step as ci.yml runs it (440 passed, 1 skipped: `test_date_change_revalidation_integration.py`'s
  today case skips, as written, on a day that is not a business day, Sunday 2026-12-20); ruff, ruff format, mypy clean;
  pytest unit with CI=true and an empty Hypothesis directory: 2 235 passed, 7 xfailed, 1 failed,
  `test_vat_pack_review_tripwire` (by design: the VAT review is pending); the five value-date properties at 3 000
  examples with random seeds (3014885040, 3672891021, 2521637336): all pass; golden run (41 cases, 0 gaps) and golden
  check --base origin/main; rule_packs check; make rates and make rule-packs leave the migrations unchanged; make eval
  (182/182, reconciliation 96.00 %, 0 wrong); web eslint, tsc, vitest (816 passed); no page changed, so no spec of its
  own: the full E2E suite on stack A on a fresh reset, 85 passed, the regenerated screenshots restored; no timed path
  changed, the 50k nightly on a fresh reset all the same: 26.3 s (budget 300 s; second nightly 25.9 s; 240 valued
  payments noted, all read at their value dates; no new SQL read, so no new EXPLAIN); scripts/check-migration-order.sh
  origin/main.

## 15. As built: review round 10 (2026-12-21)

Two lows, the round-9 verifier's verdicts (ADR-0015 « M3b-1 follow-up review round 10 »), both fixed, nothing left
open. Tests and texts only: no engine, card or SQL change, no migration. Each finding checked first on 1cc454b: the
verifier's mutants planted in PROGRESS (the USD quote of round 7's entry replaced by each form) and in §12 (P-C's
sentence) pass card.test.ts and the P-C text guard.

- **Every form of a currency** (new:amount-guard-misses-currency-forms, low). Round 9's amounts guard read a figure
  then « € », a dollar sign, euro(s), dollar(s) or three capitals, and checked the figure and the unit only. Planted
  in PROGRESS, these passed it: `161,51 US $` (D1), `161,51 usd` (D2), `161,51 Dollars` (D3), `161,51USD` (D4),
  `161,51 Euros` (D6), a quote without inner spaces (D10), `161,51€` (D12), `161,51 USD$` (D13), `161,51 Eur` (D14),
  `1 61,51 €` (D15, read from `61,51`); and `USD 161,51`, `eur 161,51`, `161,51 £`, `161,51 €$`, `40 Euros`,
  `161,51 Usd`. `card.test.ts` now reads, in « the docs quote the card's own words »:
  - a quote with its inner spaces or none, up to the first closing guillemet (`quotes`, used by every guard of that
    block; §16 reads an outer quote whole);
  - a figure: a whole run of digits with its sign (« - » or « − ») and the single spaces, commas, points and slashes
    between its digits (`saysWhole`'s numbers), read from its sign or its first digit;
  - its currency, after one space or none: a word of letters and currency signs (`\p{Sc}`) holding a sign, « US $ »,
    « $ US », a word ending in euro(s) or dollar(s) in any case, three capitals, or three letters forming an ISO 4217
    code in any case (the runtime's list, `Intl.supportedValuesOf("currency")`; a test checks it holds EUR, USD, CHF
    and TOP). Any other word after a figure (« 2,5 ans », « 2027 non ») is not a currency;
  - printed: one space (the card's no-break spaces are spaces once the text is flattened), then two decimals and « € »
    or an ISO 4217 code in capitals other than EUR, or a whole figure and « euros »;
  - before a figure, never: a word holding a currency sign, « US $ », « $ US », a word ending in euro(s) or
    dollar(s), or an ISO 4217 code in any case, with no letter or currency sign before it, then one space or none and
    a figure (its sign « - », « − » or none) that no letter or digit follows (COMPLIANCE's `/MOTIF TOP0123456789AB` is
    a reference: TOP is an ISO code).
  « reads every form of a currency and refuses each one money() does not print » (§16: renamed « pins the currency
  forms of review round 10 ») pins the reader (a quote without
  inner spaces), 11 forms accepted (the card's no-break spaces, `money()`'s grouping, words after a figure, the
  reference) and 26 refused; with round 9's guard the reader and 22 of the 26 fail. Spaces stay flattened: two spaces
  before a unit read as one, as every guard of the block reads the docs.
- **A report, not a statement** (new:pc-guard-said-exemption-admits-statement, low). Round 9's `_pc_stated` passed any
  match whose clause (from the last « . » or « ; ») held « said », so D7 (« as round 7 rightly said, » before the
  claim) and D7b (« said so, and it holds: » before it) passed; so did D8 (F-C's with a typographic apostrophe) and
  D9 (« under » for « in »). Now a match passes only right after « said », « that » or not, then « P-C is » or
  « a payment (P-C) is » (`_PC_REPORTED`, read in the 40 characters before the match): round 8's three reports, in
  PROGRESS, ADR-0015 round 8 and §13, read so (§16 replaced the rule: only a match inside a quote passes). The text is
  read with U+2019 as « ' », and the pattern reads « paid before » F-C's, its or the (« invoice's » or not) « due
  date », a parenthesis or not, a comma or not, then « either way », « both ways », or « in », « under », « at », « on »
  or « for », then « both », « either », « each », « every » or « all », « of » or not, « the », « its », « their » or
  none, then reading(s), date(s) or way(s). `test_the_p_c_guard_exempts_only_a_report_of_what_a_text_said` (§16
  replaced it) pins 24 phrases, assembled at run time so the file states none: 18 stated (D7, D7b, a « said » earlier in the clause, D8, D9, « at both its dates », « saisie »…) and 6
  reports or other claims; 15 fail with round 9's guard.
- **Texts made exact:** round 9's entries (PROGRESS, ADR-0015 round 9, §14) and the round-9 phrase test's docstring
  said more than round 9's guards read (« every amount », « a report of what a text said »); they now say what round 9
  read (the amounts in the quotes, a clause holding « said »), each pointing to round 10.
- **Mutants re-planted, each killed:** in PROGRESS, D1 to D6, D10, D12 to D15 and nine more forms (`USD 161,51`,
  `161,51 £`, `161,51 €$`, `161,51 euro`, `40 Euros`, `1 61,51 USD`, `eur 161,51`, `161,51 Usd`, `161,51 $ US`); round
  9's O21 again. In §12, D7, D7b, D8, D9 and seven more (a parenthesis, `at both its dates`, a « saisie » clause, `of
  the`, `both ways`, a « said » clause before a new subject, its invoice's with U+2019). The guards' own: X7 (euro
  singular unread) and X8 (dollar singular unread), the euro/dollar word case-sensitive, the space unchecked, round 9's
  figure, « US $ » or « $ US » unread, lower-case ISO codes unread, capitals read before a figure, any three capitals
  printed, EUR printed, euros with cents, the currency-first check dropped or without its lookahead, quotes needing
  inner spaces, signs other than $ and € unread, capitals unread after a figure (each fails the vitest); X14 (`its`
  dropped from « at both its dates »), X19 (`said` loosened to `sai…`), the « said P-C is » anchor dropped, round 9's
  clause rule back, « that » or « a payment (P-C) » dropped, no U+2019 normalisation, « under », « on », « each »,
  « of », « both ways » or the parenthesis dropped, the window cut to 15 characters, any « said » clause exempt (each
  fails the phrase test). A redundant lookbehind of the first draft (a leftmost match already starts a run at its first
  digit) was removed after its mutant survived.
- **Not changed:** COMPLIANCE, CALCULATION_RULES and the design (their quotes pass both widened guards); no engine,
  card or SQL code.
- **Runs (review round 10):** the new vitest fails with 1cc454b's guard (the reader and 22 of the 26 refused forms)
  and the new phrase test with 1cc454b's `_pc_stated` (15 of 24); both pass on the fix, and the sweeps above kill
  every mutant. Then on stack B a fresh `supabase db reset` and `supabase test db` (63 files, 3 755 tests, PASS); types
  gen, no diff; the db job's integration step as ci.yml runs it: 440 passed, 1 failed,
  `test_repayment_request_reads_integration.py`'s keyed-reads test, which hit the API's 8 s statement timeout in
  `private.run_advance_checks` at a machine load of about 12 (four cores shared with other agents' runs); that file
  alone on a fresh reset at a load of about 3 passes (1 test, 10 s). The date-change revalidation test's today case,
  skipped on Sunday 2026-12-20 in round 9, ran and passed (Monday 2026-12-21 is a business day). ruff, ruff format,
  mypy clean; pytest unit with CI=true and an empty Hypothesis directory: 2 259 passed, 7 xfailed, 1 failed,
  `test_vat_pack_review_tripwire` (by design: the VAT review is pending); the five value-date properties at 3 000
  examples with random seeds 1927991713 and 4100931923: all pass (about 52 minutes a seed on the shared machine; a third
  seed's run was stopped by the two-hour limit of the background job, before its end, with no failure); golden run (41
  cases, 0 gaps) and golden check --base origin/main; rule_packs check; make rates and make rule-packs leave the
  migrations unchanged; make eval (182/182, reconciliation 96.00 %, 0 wrong); web eslint, tsc, vitest (817 passed); no
  page changed, so no spec of its own: the full E2E suite on stack A on a fresh reset, 85 passed, the regenerated
  screenshots restored; no timed path changed, the 50k nightly on a fresh reset all the same: 25.2 s (budget 300 s;
  second nightly 33.2 s; 232 valued payments noted, all read at their value dates; no new SQL read, so no new EXPLAIN);
  scripts/check-migration-order.sh origin/main.

## 16. As built: review round 11 (2026-12-21)

Four lows, the round-10 verifier's verdicts (ADR-0015 « M3b-1 follow-up review round 11 »), all fixed, nothing left
open. Tests and texts only: no engine, card or SQL change, no migration. Each finding checked first on 4681efd: the
verifier's doc mutants planted in PROGRESS (N1, N1b, N2, N3 and N4 in place of round 7's USD quote) pass card.test.ts,
those planted in §12 (N5, N5b, N6) pass the P-C guard. The orchestrator's convergence note (rounds 8 to 10 each added
guard code, and each round's new guard code produced new lows) set the way: each text says exactly what a guard reads,
a scanner where nesting matters, the patterns pinned by phrases read and not read, no guard feature beyond the
findings. (Review round 12, §17, corrected this section's counts and what it said of the pins.)

- **Quotes, read by a scanner** (new:quote-reader-stops-at-nested-close, low). `quotes` in card.test.ts: an opening
  guillemet opens a quote and a closing one closes the last quote still open; a quote is the text between them, its
  inner quotes as written, without the whitespace at either end, in the order of the opening guillemets (an outer quote
  before its inner ones); a closing guillemet with no quote open, or an opening one never closed, throws, so a text
  whose guillemets do not pair fails the block (the nine texts it reads pair theirs; COMPLIANCE's FAC-05 and the list of
  renamed tests below each hold one nested quote, read whole now). Every guard of the block uses it: the three lines of brief C item 3, the quotes with
  « au lieu de » (an outer quote whose inner quote holds « au lieu de » holds it too, so it must be found whole in a
  note), round 8's currency check and the amounts.
- **Amounts** (new:amount-guard-plus-sign-us-dollars-unpinned, low). A figure's sign is « - », « − », « + » or « ± »;
  the printed form takes none, « - » or « − » (money() prints none or « - »; « − » stays for the invoice lines
  CALCULATION_RULES quotes), so `+161,51 USD` and `±161,51 USD` fail. A figure's currency is the word after it (one
  space or none) or, if that word is not a currency, the next word one space on: `161,51 US dollars` and `161,51 en $` fail (a
  two-word currency is never printed). « US $ » is read so and is no longer an alternative of its own. (Round 11 said
  the guard gives the same verdict with it put back, from 400 000 random strings of tokens; it does not on
  `161,51 en US $`, §17.) A currency before a figure reads the same signs
  (`USD +161,51` and `€ −161,51` fail) and is read without round 10's condition that no letter or currency sign stand
  before it (its lookbehind; without it `A$ US 161,51` fails too). Round 8's currency check is a named function, `centsInCurrency`, on
  `\d,\d{2} ([^\s),]+)`: round 8's `-?\d{1,3}(?: \d{3})*` before the comma read the same words (each match ends at the
  same word whichever digit it starts from).
  Texts: round 9's « an ISO code » (PROGRESS, ADR-0015 round 9, §14) is three capitals, as round 9 read them
  (`/^[A-Z]{3}$/`: `161,51 ABC` passed it); round 8's currency check (PROGRESS, ADR-0015 round 8, §13) read « € » or
  three capitals, and its quote reader read from an opening guillemet and a space to a space and the first closing
  one; round 9's matcher (ADR-0015 round 9, §14) is described with a number covering the quote too; round 10's
  entries (PROGRESS, ADR-0015 round 10, §15) say a quote was read up to the first closing guillemet, a figure's sign
  « - » or « − », and that the guard refused what it read, not every amount money() does not print.
- **The P-C guard** (new:pc-guard-report-then-endorsement-passes, new:pc-guard-branches-unpinned, low).
  `_PC_REPORTED` and its 40-character window are gone: a match passes only inside a « … » quote (`_quoted`, the same
  scanner in Python: the quote's opening guillemet before the match, its closing one at or after the match's end;
  guillemets that do not pair raise), and the pattern is read case aside (`re.IGNORECASE`: N6's capital P). Round 8's
  three reports quote what §12 and the docstring said at 5d3b420: « paid before F-C's due date either way » and « paid
  before its due date either way ». The pattern is otherwise round 10's.
- **Pins**, tables of phrases read and not read (round 12 added rows and renamed them, §17):
  - card.test.ts « reads a text's quotes, outer and inner, from balanced guillemets only »: six readings, four texts
    that throw, N1 and N1b, and `figures` across a line break;
  - « finds these quotes whole in a text, and not those that cut a number »: 14 rows (the sign « − », a no-break space,
    a point, a date's last part, a later place, an overlapping place, a quote not there, the four boundaries);
  - « takes these phrases as printed and refuses those »: 36 rows (N2, N3, N4, `±`, M13, M14,
    `−40 euros`, `1.61,51 €`, `1/61,51 €`, `161,515 USD`, `161,51 € TTC`, `161,51 en ABC`, `A$ US 161,51`,
    `STOP 12`…);
  - « checks the word after a figure's cents as round 8 does: these pass, those fail »: 15 rows;
  - test_engine_value_date.py `test_the_p_c_pattern_reads_these_phrases_and_not_those`: 39 phrases (P1 « for »,
    P2 « every », P3 « all », P4 « their », P5 « ways », N6, « unpaid », a parenthesis holding one, two commas,
    « both way »…); `test_the_p_c_guard_passes_a_match_only_inside_a_quote`: 12 (N5, N5b, two more reports, round 8's
    quoted reports, a quote closed before the match, opened after it, closing inside it, the match in one quote of
    two, an inner quote inside it); `test_the_quote_spans_need_balanced_guillemets`.
- **Names and comments.** The comments of both blocks say what each reader reads. Renamed, as they said more: round
  8's vitest (« in the file's currency ») is « finds each quote with « au lieu de » of these texts whole in a note the
  card prints, and checks its currency (review round 8) »; round 9's « finds a quote in the card's words only with
  its figures whole » is « finds a quote in a text only with its numbers whole (review round 9) » and « quotes every
  amount as the app prints one, in every quote of these texts » is « checks each amount it reads, in every quote of
  these texts, against the printed form above (review round 9) »; round 10's « reads every form of a currency and
  refuses each one money() does not print » is « pins the currency forms of review round 10 »;
  `test_no_text_says_p_c_is_paid_before_f_c_s_due_date_in_both_readings` is
  `test_no_listed_text_matches_the_p_c_pattern_outside_a_quote`; round 9's and round 10's phrase tests are replaced by
  the two tables above. §13 to §15 point to the new names.
- **Mutants on the final guard code**, each planted in a copy of the test file beside it (the tools stay outside the
  repo). card.test.ts: 114 planted, 109 killed; the last below, which round 11 called equivalent, is not (round 12
  kills it, §17), so 110 killed and 4 equivalent:
  - the scan run to `at <= text.length` (`text[text.length]` is no guillemet);
  - `else if` made `if` in the scan (a character is not both guillemets);
  - the next place searched from `at + 2` (two places one apart need a quote of one repeated character; a search of
    every string of up to seven characters from « 1 », « a », a space, a comma, « - » and « / » finds none where the
    first place cuts a number and the second does not);
  - a missing next word read as `x` instead of an empty word (neither is a currency);
  - not equivalent: round 10's « US $ » alternative put back (as above).
  P-C guard: 56 planted, 51 killed, 5 equivalent:
  - `readings?`, `dates?` or `ways?` without its « s » (a text with a match is refused, and the singular matches
    wherever the plural does);
  - `a <= m.start()` for `a < m.start()` (an opening guillemet is never a match's first character);
  - `elif` made `if` in `_quoted` (as above).
  Killed among them: M13, M14, P1 to P5 (P6, « unsaid », and P10, the window, went with `_PC_REPORTED`), the scan
  closing the first quote opened, a closing guillemet with no quote open skipped, a quote never closed allowed, changes
  to the signs, separators, anchors, quantifiers and alternatives of the amount patterns and of round 8's check (not
  all: §17), the quote rule's comparisons, `any` for `all`, the case flag and the U+2019 reading. The verifier's doc mutants planted on the fix
  (N1, N1b, N2, N3 and N4 in PROGRESS; N5, N5b and N6 in §12) and eight more (`±161,51 USD`, `USD ±161,51`,
  `1200 euros`, `€ −161,51`, an unclosed quote in PROGRESS; « for both readings », « in both their readings » and a
  report then an endorsement in §12) each fail their guard.
- **Tests first.** On 4681efd's guard code the new vitest tables fail 16 rows (the reader's two nested readings, its
  four unpaired texts, N1, N1b, N2, `±`, N3, `USD ±`, N4, `en $`, `en ABC`, `A$ US 161,51`) and the new pytest tables 11 (N6, N5, N5b, two more
  unquoted reports, four quoted matches, the inner quote, a quote closed before a report); the renamed P-C guard fails
  on round 8's three unquoted reports until they quote. The pins of M13, M14 and P1 to P5 pass on 4681efd (they pin
  code that was right; each kills its mutant).
- **Not changed:** COMPLIANCE, CALCULATION_RULES and the design (their quotes pass every guard; FAC-05's outer quote,
  read whole, holds no amount); no engine, card or SQL code.
- **Runs (review round 11):** the new tables fail with 4681efd's guard code as above and pass on the fix; the sweeps
  above, on the final code. Then on stack A a fresh `supabase db reset` and `supabase test db` (63 files, 3 755 tests):
  2 failures, both in `046c_declarations_statement.test.sql` (tests 21 and 23, the known timing flake under load; the
  machine's load was about 8 to 14), and that file alone on a fresh reset at a load of about 3.4 passes (29 tests);
  types gen, no diff; the db job's integration step as ci.yml runs it (441 passed); ruff, ruff format, mypy clean;
  pytest unit with CI=true and an empty Hypothesis directory: 2 275 passed, 7 xfailed, 1 failed,
  `test_vat_pack_review_tripwire` (by design: the VAT review is pending); the five value-date properties at 3 000
  examples with random seeds 3816722037 and 1246978932: all pass (about an hour a seed); golden run (41 cases, 0 gaps)
  and golden check --base origin/main; rule_packs check; make rates and make rule-packs leave the migrations unchanged;
  make eval (182/182, reconciliation 96.00 %, 0 wrong); web eslint, tsc, vitest (821 passed); no page changed, so no
  spec of its own: the 20 specs that run on either stack, on stack B (76 passed); then the full suite on stack A on a
  fresh reset (switch-on's project depends on both others, so asking for the three specs that need stack A's port ran
  all 85 tests): 83 passed, 1 failed (funds-own-credits' « our own transfers offer no payment links » on desktop, its
  5-second wait for the P0 review run out on the machine shared with other agents' runs; it passed on stack B in this
  round) and switch-on did not run after it; on a fresh reset, funds-own-credits (desktop and mobile) and switch-on
  alone: 9 passed; the regenerated screenshots restored; no timed path changed, so no 50k run and no new SQL read;
  scripts/check-migration-order.sh origin/main.

## 17. As built: review round 12 (2026-12-27)

Three lows, the round-11 verifier's verdicts (ADR-0015 « M3b-1 follow-up review round 12 »), all fixed, nothing left
open. Tests and texts only: no engine, card, SQL or guard code changed (the readers and patterns are round 11's, to the
letter), no migration. Each finding checked first on 8f44489: the « US $ » alternative put back (A11) and 23 of the
verifier's 26 mutants survive there; 39 phrases collected by pytest; round 11's tables fail 16 vitest rows and 11
pytest rows with 4681efd's guard code.

- **« US $ » as one word is not equivalent** (new:us-dollar-alternative-not-equivalent, low). `161,51 en US $`: the
  guard reads the word after the figure (`en`) and the next one (`US`), neither a currency, so it reads no amount and
  passes the phrase, as round 10's guard did; with « US $ » put back as one word, the next word is a currency and the
  phrase is refused. Verdict kept: passed, the third word is not read; the comment says so and a row pins it, which
  kills A11. Round 11's fuzz never built the form. §16's, ADR-0015 round 11's, PROGRESS's and the commit message's
  counts are corrected: 110 killed and 4 equivalent in card.test.ts, nine equivalent in all.
- **Counts** (new:round-11-counts-wrong, low). 39 phrases, not 40; 16 rows fail with 4681efd's guard code, not 14
  (`161,51 en ABC` and `A$ US 161,51` were missing from §16's list).
- **What the tables pin** (new:reader-tables-claim-more-than-pinned, low). Round 11 said they pin every branch of the
  readers, so that any change that changes what is read fails. They pin the phrases they hold. The comments and the
  texts of round 11 now say that; the tables' names no longer say « each branch » (§16 has the new names); every row
  of round 11's three vitest tables names what it pins. Two descriptions are made exact: a currency before a figure
  is refused when no letter or digit follows the figure or its start up to one of its separators (`USD 161,51x` and
  `TOP 2026/12AB` are refused, `TOP0123456789AB` is not); in the printed form the space stands between the figure and
  its currency.
- **Rows added** for the 23 survivors and for what a sweep of single changes to each pattern left alive:
  - card.test.ts: a four-deep quote and « Au lieu de » with a capital (`figures` reads it in lower case); 7 more rows
    where a quote cuts a number or not (21), 21 more of amounts (57), 7 more of round 8's check (22); then loops: the
    characters that are no sign, no separator, no part of a word, that may follow a figure or that do not end the word
    after its cents; eight near forms of `$ US`; « euro » and « dollar » with a letter dropped, changed or doubled;
  - test_engine_value_date.py: 14 more phrases (53), 3 more of the quote rule (15: a quote closing right after a
    singular « reading », « date » or « way »); `test_the_p_c_pattern_is_read_to_the_letter` (seven phrases holding
    every word of the pattern: a character dropped, replaced or doubled, or a word doubled, is not read);
    `test_the_p_c_guard_reads_every_match` (V24). A comment above the text guards says that each refuses the wordings
    its pattern reads, not every way to say the same thing.
- **Mutants, on the tables of this round.** Round 11's 170: 161 killed, 9 equivalent (§16). The verifier's 26: all
  killed (V25, artificial, by the four-deep quote). The sweep, by a script outside the repo that makes one change at a
  time in each pattern (an atom dropped, made optional, repeated or widened; a class one member shorter or one of
  eight characters longer; a quantifier, an anchor, a group, a branch or a flag changed): the 13 patterns of the
  vitest block, 440 mutants, 235 killed by round 11's tables, 355 now; the P-C pattern, 633 mutants, 197 then, 604
  now. The 85 and 29 survivors gave the guards' own verdict on every text of a search: for the amounts 2 578 428
  strings (every string of up to five of thirteen tokens and of up to seven of eight), for round 8's check 965 328, for
  the numbers 836 666 pairs of a text and a part of it, for the P-C pattern 478 407 texts (its claims with one
  character changed, bare and quoted, and random strings of its words). The first search does find A11's phrases.
- **Tests first.** The guard code did not change, so the new rows pass on 8f44489's; what they catch is its mutants:
  A11 and the 23 of the verifier's pass round 11's tables and fail these (planted one by one in the test files, run by
  vitest and pytest).
- **A race in this slice's E2E spec**, found by this round's own full run (83 passed, one failed: « a payment valued
  before its booking counts from its value date », desktop), not by the verifier. The spec opened the file once the
  payment was matched; the worker allocates it in a later job, and the file's page reloads itself only while its
  calculation is marked to be made again, so a page opened between the two kept the figures from before the payment.
  The spec now waits for the payment to be allocated; its assertions are unchanged. Shown on the local stack with the
  « allocate » message held back 15 seconds: the spec as it was fails with the same error, the new one passes. (Holding
  the allocation by a table lock instead does not show it: the worker reads its queues in turn, so the engine waits
  too and the page keeps reloading.)
- **Not changed:** COMPLIANCE, CALCULATION_RULES, the design; no engine, card or SQL code.
- **Runs (review round 12):** pytest 2300 passed, 7 expected failures, and `test_vat_pack_review_tripwire` failing by
  design (the VAT review is due); the five value-date properties at 3000 examples with two random seeds (1803128028,
  1497283763); ruff, mypy, golden run and check, rule-pack check, `make rates`, `make rule-packs` (migrations
  unchanged), `make eval`, the migration order; vitest 821 passed, eslint, tsc; after a fresh reset, pgTAP 3755 tests
  in 63 files, the generated types identical, the integration step 440 passed and one skipped (it needs a business
  day; 2026-12-27 is a Sunday); the full E2E suite 85 passed with the spec corrected. No 50k run: no timed path
  changed.

## 18. As built: review round 13 (2026-12-27)

One low, the round-12 verifier's verdict (ADR-0015 « M3b-1 follow-up review round 13 »), fixed, nothing left open.
Tests and texts only: no engine, card, SQL or guard code changed (the readers and patterns are round 11's, to the
letter), no migration. Checked first on be64021: the 17 changes named by the finding (15 in card.test.ts, two in
test_engine_value_date.py) pass round 12's tables, and the guards give the verdict the finding states on each phrase.

- **What was missing** (new:guard-tables-logic-mutants-unpinned, low). Round 12's sweep changed the patterns, one
  thing at a time, not the code that uses them: a guard reading only the last amount of a quote (W25), only the first
  or the last currency before a figure (W15, W41), no « dollars » or « euros » before a figure (X9), no lower-case
  code in the next word (X6), or only the first U+2019 of a text (Z1) passed every test.
- **The finding's phrases, as rows** with the guards' verdicts, each comment naming what the row pins; « each amount
  read, the third too » now says « the last of three amounts read ».
- **The same gap elsewhere, closed by combinations rather than one more phrase each.** card.test.ts, four tests:
  - each of 32 figures with each of 47 words: after it with one space, another whitespace or none, one word later, and
    before it; each two words after a figure; every ISO 4217 code of the runtime's list, in capitals and lower case;
  - a refused amount at each place of a list of six; round 8's check on each word, sign and place;
  - every part of three texts, as a quote, against the numbers marked by hand in those texts (a quote is found where
    it starts and ends outside every number);
  - a whole quote at each place of six, each separator between digits, each whitespace trimmed, a text's quotes in
    order, the words of the errors.

  The verdict expected comes from the list a figure or a word stands in, as the comment above the readers defines it,
  not from the readers. test_engine_value_date.py: a match outside a quote (or inside one) at each place of six, each
  match returned whole and in order, a U+2019 at each place of a text and no other character read as one, a quote
  opened inside a match, the words of the errors. A few rows more: a digit, a letter or a quotation mark that only
  looks like one the guards read.
- **Mutants, on the tables of this round.** The finding's 17 and the 63 others its verifier planted: all killed. A
  sweep, by a script outside the repo, makes one change at a time in the code around the patterns: an operator, a
  condition, a branch, a number, a string or a statement changed or dropped; a list cut to its first item, its last,
  all but one, every second one; one of 44 kinds of figure or word left out of a condition, or let in. In
  card.test.ts, 4 001 mutants: 1 855 killed by round 12's tables, 2 670 now. In the P-C guard, 116: 86 then, 110 now.
  The 1 331 and six left gave the guards' own verdict on every text of a search: in card.test.ts 183 998 phrases of
  figures and words, 121 606 for round 8's check, 34 180 pairs of a text and a part of it and 9 330 texts with
  guillemets; for the P-C guard 498 708 texts of its claims and guillemets. Of the 1 331, 1 309 leave out of a
  condition, or let into it, one kind of figure or word. They are not all equivalent: the round-13 verifier's search,
  on more characters than this one, found texts on which six of the 1 331 differ from the guards, whose verdict is the
  right one. One finds 5 000,00 inside the figure 5 000,005; four read only the first or the last two or three currencies
  before a figure; one takes IDR written with a dotless i for a currency. The two rows and the line added since (§19)
  kill all six. One of the P-C guard's six changes the extract an error quotes, not the verdict. Round 12's pattern
  mutants: 355 of 440 killed, as then, and 607 of 633 (604 then), the others with the guards' verdict on the same
  searches; three of round 11's nine equivalents (`readings?`, `dates?` or `ways?` without its « s ») are killed, since
  a match is now pinned whole.
- **Tests first.** The guard code did not change, so the new tests pass on be64021's; what they catch is its mutants,
  which pass round 12's tables and fail these.
- **Not changed:** COMPLIANCE, CALCULATION_RULES, the design; no engine, card, SQL or guard code; no page.
- **Runs (review round 13):** pytest 2304 passed, 7 expected failures, and `test_vat_pack_review_tripwire` failing by
  design (the VAT review is due); the five value-date properties at 3000 examples with two random seeds (2756894519,
  3626546881); ruff, mypy, golden run and check, rule-pack check, `make rates`, `make rule-packs` (migrations
  unchanged), `make eval`, the migration order; vitest 825 passed, eslint, tsc. After a fresh reset, pgTAP: 3753 of
  3755 tests in 63 files, 046c's tests 21 and 23 failing (its known timing flake under load, the machine's load
  average at 6 to 9) and the file passing alone at a load of 2.5 (29 of 29); the generated types identical; the
  integration step 440 passed and one skipped (it needs a business day; 2026-12-27 is a Sunday). The full E2E suite 85
  passed, its regenerated screenshots restored: no page changed. No 50k run: no timed path changed.

## 19. As built: brought down from the later slices (2026-12-28)

What the reviews of M3b-2, M3b-3 and M3b-4 (and the round-13 verifier of this branch) found that is wrong here too
(ADR-0015 « M3b-1 follow-up: brought down from M3b-2, M3b-3 and M3b-4 »). Built in two parts, engine and pages (A),
tests under load and refresh (B), then joined and read whole. Tests first: each new test fails on
44a7a03, or, where the code was right, on the change it is there to catch. (Its verifier then found five more: §20.)

- **The payment a file hors calcul does not impute** (A2). `CashEvent.booking`, `value` and `days()`; the loader and the
  golden harness give each allocation its payment's own two dates; the replay's note is dated on `days()[0]`. Golden
  `b2b_invoice/payments-hors-calcul` (five payments round a judgment and our start; 42 cases); `test_engine_hors_calcul_cash.py`
  (pure) and a test through the job; card.test.ts prints the golden's five notes, and CALCULATION_RULES' sentence is held to the
  card's words. On joining, the golden showed the same payment noted « retenu à sa date de valeur » as well:
  `value_dates.choose` now leaves out of its notes the payments the reading used does not impute (a day on or after
  `Replay.frozen_from`); five cases on each side of that day, eight mutants, all killed.
- **The client page and the file's card before our start** (A3). `accessories.ts` holds the kinds of invoice whose pack
  counts components there, with the pack's code, and `pack-components.fixture.json`, written by
  `test_card_wiring.py`, holds them to the committed packs; M3b-2 adds the consumers' row. The card's half was not in
  part A; it is ported on joining (`beforeStartWords`): 16 cases in `before-start.fixture.json`, written by hand, which
  `test_card_wiring.py` holds to the loader's `_policies` and `rules.claims`, and vitest to the page (26 since §20,
  29 since §22, 32 since §23, 38 since §24).
  The reason « the waiver's clause when no pack computes a claimed component » (V4 of M3b-2's round 13) came with §20.
- **The log's chunk read** (A4). M3b-2's migration moved here as `20261209090200`, with pgTAP `053c` (7 tests) and the
  integration test. Each half of the fix alone fails `053c`; with sorts allowed on a freshly reset database, tests 2, 5
  and 7 fail (42 254 index entries read, or 84 258 on a second run, for 4 files, and 42 254 for 2 000).
- **The guards' tests and the missing rate** (A1, A5). Two rows and one line in card.test.ts; two tests in
  `test_engine_rules.py` (a semester without a rate, a category of creditor without a day).
- **Tests under load** (B1–B4). `046c` and `046b` (`pg_temp.after_clock()`), `037` test 77 (20 and 0 calls of the probe,
  at most ten rows read per line of the backlog), the repayment requests' reads (rows and pages; the night's checks over
  10 000 planted advances take 3.4 s at rest, the size of the plant, for a job that has no time limit), the scale guards
  of the client's statement (CSV and PDF) and of the commission (CPU time). Each regression they guard was planted and
  fails its test; each passes with two processes loading the machine.
- **Pages that follow the worker** (B5, B6). `lib/payments/pending.ts`, `lib/calc/recalculating.ts`; `AutoRefresh` on the
  payment, file, debits and « À traiter » pages. The debits page reads two things more, both already readable by its
  users: whether a statement is waiting for its import, and the bank's codes of the lines shown. New Playwright project
  `worker-steps`, alone after the others, because it holds the worker's one loop; new screenshots
  `m3-payment-matching` and `m3-file-recalculating`; `m3-mandate-accessories`, `m3-file-calc` and `m3-file-terms`
  re-taken.
- **Files already computed** get the new note and words at their next calculation (the nightly at the latest); the
  summary's older rows are worded without the day they do not hold.
- **Runs:** pytest 2356 passed, 7 expected failures, and `test_vat_pack_review_tripwire` failing by design (the VAT
  review is due); the five value-date properties at 3000 examples with two random seeds (2554185448, 1957012955);
  ruff, mypy, golden run (42 cases, 0 gaps) and check, rule-pack check, `make rates`, `make rule-packs` (migrations
  unchanged), `make eval` (mapping 182 of 182; reconciliation 96.0 % automatic, 0 wrong), the migration order; vitest
  871 passed, eslint, tsc. After a fresh reset, pgTAP 3762 of 3762 in 64 files (046c included, at a load average of 3 to
  6); the generated types identical; the integration step 443 passed. The full E2E suite 86 passed; only the screenshots
  of the pages changed are kept. The 50,000-file runs, each with its load average: `docs/benchmarks/engine.md`, « The
  log's chunk read, keyed whatever its statistics » (nightly 47.2 s, statement import 59.6 s, allocation 74.8 s,
  boarding 284 s, all within budget).

## 20. As built: the verifier's round on §19 (2026-12-28)

Two mediums and three lows, all fixed (ADR-0015, the « brought down » block). Tests first: each new test fails on
76d82c6, or, where the code was right, on the change it is there to catch.

- **A waiver from origin only lowers** (both mediums). M3b-2's reading, settled in its review rounds 7 to 9, is brought
  down as built there: `rules.waived_by` and `rules.claims`, `ClaimPolicy.scope`, the loader's `_policies`,
  `lib/calc/claim-policy.ts` (one reading for the file's card and the client's page) and its 17 cases
  `claim-policy-chain.fixture.json`. The comments keep M3b-2's round numbers; the founder questions 6 and 7 they cite are
  PROGRESS' 28 and 29.
  - Goldens (`b2b_invoice/`, 10 000,00 € at 3 × the legal rate, our start 01/03/2026, read at 30/09/2026; the fractions
    are in their headers): `waiver-from-origin-dated-as-the-command` 10 000,00 € (76d82c6: 10 377,04 €),
    `-never-raises-before-start` 10 468,40 € (10 613,92 €), `-lowers-before-start` 10 468,40 € (10 613,92 €),
    `-removes-one-before-start` 10 573,92 € (10 613,92 €). 46 cases.
  - Three Hypothesis properties: any waiver never raises a day; as the command stores it, neither; one that reaches
    every version lowers each day to what it still claims.
  - Database: each golden's file with its waiver recorded through `public.set_claim_policy`, replayed to the cent and
    through the job, which the command's own mark starts; the 17 cases through the loader and `account_calc_card`; a
    policy of another portfolio of the mandate never read.
  - Pages: « ; non réclamés depuis l'origine (renonciation, mandat, art. 8) : […] » on the version in force, on each
    version to come (each has its own line) and on the days before our start; the client's page the same.
- **The card's words before our start** (low). Ten cases more in `before-start.fixture.json` (26), held to the loader and
  `rules.claims` on one side, to the rendered card on the other: a waiver dated on the first version's own day, which is
  our start; two versions from one day; a version that claimed nothing with a waiver; a component the seller billed that
  the pack does not compute. `sellerIncluded` has its own test. The verifier's five changes (W2, W5, W10, W11, W12)
  fail them.
- **« À traiter »** (low). `worker-steps.spec.ts`, desktop and phone: opened before the matching, the payment leaves the
  list; the tab « Rapprochés », opened before the allocation, shows the rule that matched it, then « Imputé », with no
  reload. The condition without `awaitsAllocation` fails there.
- **Benchmarks** (low). The guards on CPU time are the client statement's (CSV and PDF, `test_statement_scale.py`) and
  the commission's; the statement import's bounds the time elapsed. Corrected in `engine.md` and in the two texts that
  said « the statement's ».
- **Mutants:** 43 planted in the engine, the loader, the two pages and « À traiter ». 41 killed, five of them by the
  database tests only. The other two are equivalent: a waiver from a date let into `waived_by` (`claims` gives it waivers
  from origin only), and the loader's cut-off set to the scope's own first day without comparing it with the narrower
  scope's (the versions kept all begin before that one).
- **Not changed:** no migration, no new SQL read; the legal texts, the pack, COMPLIANCE's open questions.
- **Runs:** pgTAP 3762 of 3762 in 64 files; types identical; the CI job's integration step 466 passed; pytest 2386 passed,
  7 expected failures and `test_vat_pack_review_tripwire`, failing by design; the value-date properties and the three
  waiver properties at 3000 examples, two random seeds (47553146, 1875929269); golden 46 cases without a gap and
  `golden check --base origin/main`; rule packs check; `make rates` and `make rule-packs` change no migration; `make eval`
  (mapping 182/182, reconciliation 96.00 %, 0 wrong); ruff, mypy, eslint, tsc; vitest 907; the full E2E suite 86 passed
  (desktop, phone, the switch and the worker's steps); migration order. The 50k nightly 39.9 s at a load average of 7.6
  to 9.7 (budget 300 s, `docs/benchmarks/engine.md`); no other timed path is touched. Screenshots: `m3-file-terms`
  (desktop and phone), which now shows both versions to come; the others put back, their pages unchanged.

## 21. As built: the verifier's second round (2026-12-28)

One medium and one low, both fixed (ADR-0015, the « brought down » block). Tests first: each new test fails on 98b9bac,
or on the change it is there to catch.

- **A portfolio's waiver from origin for a file with its own earlier version** (medium). The loader and the card kept a
  broader scope's rows strictly before the file's own first day, its waivers from origin too; the mandate's version that
  governs the file's days before that day then kept what the portfolio had waived. A waiver from origin is now kept
  whatever its day (`engine_db._policies`, `claimPolicyChain`), and it still sets no first day. The file's waiver and
  its portfolio's may then share a day and a number (each is numbered in its scope and dated from its scope's first
  version): `facts.check` compares the day and number of versions only; two rows of one scope and number stay refused.
  - Hand check, the verifier's file (10 000,00 € due 30/04/2026 at 3 × 2,62 %, our start 01/03/2026, the mandate's
    version from 01/01/2026, the portfolio's and the file's from 01/06/2026, the file's claiming nothing): 31 days of
    May, 1 000 000 × 786 / 10 000 × 31 / 365 = 6 675,62 cents, so 66,76 €, and 40,00 €: 10 106,76 € before the waiver,
    10 000,00 € after it (98b9bac: 10 106,76 € still).
  - Exact property (`test_the_policies_a_file_is_given_claim_each_day_what_the_design_says`): what the loader chooses,
    read by `rules.claims`, equals design §5.2 read on every row recorded, each day, on any scopes, with waivers as the
    command stores them and one more written by hand. The properties of §20 now run on the loader's own choice, no longer
    on a copy of it. The card's seeded search makes the same comparison.
  - 40 000 random files (seeds 1 and 7), outside the test suite: 0 differences on the loader and on the card; 98b9bac
    has 186 on each.
  - Two cases more in `claim-policy-chain.fixture.json` (19), one for the days before our start; a database test records
    the waiver, then the file's own, through `public.set_claim_policy` and reads the summaries of the file and of a
    neighbour without a version of its own.
- **Comments naming functions of M3b-2** (low). `claim-policy.ts` names the card and `beforeStartWords`, the loader's
  tests the card; one of them is renamed `…_as_the_card_s_fixture_says`.
- **Mutants:** 19 planted in the loader's choice (9), `facts.check` (3) and the card's (7), 98b9bac's code among them;
  all killed. Two passed at first (the loader keeping the portfolio's waivers only; the check of a scope's numbers
  skipping the waivers) and each got its assertion.
- **Not changed:** no migration, no SQL; `rules.claims`, `rules.waived_by` and the pages' wording; the legal texts, the
  packs, COMPLIANCE.
- **Runs:** pgTAP 3762 of 3762 in 64 files; types identical; the CI job's integration step 469 passed (a first run 468:
  `test_the_allocation_lines_check_reads_per_line`, which this slice does not touch, bounds rows read on ledger tables
  that are near empty there, and the planner may scan them: over in 2 of 9 runs); pytest 2389 passed, 7 expected
  failures and `test_vat_pack_review_tripwire`, failing by design; the value-date and the waiver properties at 3000
  examples, two random seeds (618050351, 635480237); golden 46 cases without a gap and `golden check --base
  origin/main`; rule packs check; `make rates` and `make rule-packs` change no migration; both evals; ruff, mypy,
  eslint, tsc; vitest 907; the full E2E suite 86 passed, every screenshot put back (no page changed); migration order.
  The 50k nightly 25.9 s at a load average of 4.4 to 4.7 (budget 300 s, `docs/benchmarks/engine.md`).

## 22. As built: the verifier's third round (2026-12-28)

Two lows, both in tests, both fixed (ADR-0015, the « brought down » block). No product code, no migration.

- **The clauses of a second waiver, or of a broader scope's** (low). Four changes of `before_start_clause_refs`
  (`claimPolicyApplied`) passed every test: the clause of a waiver dated after the version, of another scope's, of a
  portfolio's, or any but the first, was dropped. The code is right; no test checked the clauses of a line that cites two
  waivers. The same was missing one step further: a card or a client page printing the first clause only passed too.
  - Three cases more in `before-start.fixture.json` (29), held to the loader and `rules.claims` as the others: a mandate's
    waiver and a portfolio's, dated after the mandate's version, both removing the days before our start
    (« […] renonciation depuis l'origine, mandat, art. 8, art. 9 »); two waivers removing one component; two waivers
    leaving nothing. One test of the client page, the days and the components at once.
  - Mutants: 34 of the two lists of clauses and of the words that print them; 15 passed on 3c39991, 2 now, both
    equivalent: a waiver that claims nothing left out of the days' clauses (the version then claims nothing, and those
    clauses are not printed), and empty clauses kept (`claim_policy.mandate_clause_ref` is never empty).
- **`test_the_allocation_lines_check_reads_per_line`** (low; identical on `main`). It bounded what
  `private.check_allocation_lines` reads of the ledger for 60 lines, on the statistics autovacuum happened to leave. When
  it had last seen no row in the ledger's tables, two states fail:
  - no page either: the few rows of 60 files (61 accounts, 120 postings) are cheaper to read whole, once per line
    (3,660 accounts, 7,200 postings; bound 770);
  - the pages of rolled-back tests, which a vacuum keeps when another transaction holds the table: Postgres expects one
    row by any index and reads one that does not start from the item: every receivable account, then every posting, once
    per line, at any size (36,000 accounts and 72,000 postings with 600 files).
  - The test now posts for 600 files, checks 60 lines and analyses the two tables in its transaction. On 480 readings
    from random earlier states (rolled-back rows, vacuums that keep or drop the pages, analyses): 60 files as found, 92 of
    129 over the bound; 60 files analysed, 76 of 118; 600 files as found, 35 of 118; 600 files analysed, 0 of 115, 78 rows
    at most. It still fails when the accounts, the postings, the files or the ownership periods are not read by their key.
  - A ledger in use has rows and is analysed with them, which neither state is: the function is not changed. The file's
    five other tests pass from both states.
- **To carry when stacking:** M3b-2, M3b-3 and M3b-4 have the same test of the allocation lines, and take the three cases
  with this branch.
- **Runs:** pytest 2392 passed, 7 expected failures, `test_vat_pack_review_tripwire` failing by design; golden 46 cases,
  0 gaps, and `check --base origin/main`; rule packs check; ruff, mypy, eslint, tsc; vitest 911; migration order; pgTAP
  3762 of 3762 in 64 files; generated types identical; the integration step 469 passed. Not run again, as only tests and
  docs changed: the E2E suite and the 50k runs (§21).

## 23. As built: the verifier's fourth round (2026-12-28)

Three lows, in tests and texts, and two more of the same kind found by the runs, all fixed (ADR-0015, the « brought
down » block). No product code, no migration.

- **The clauses of several waivers, on every line that prints them** (low). The code cites them all; the tests held it only
  for the days before our start and for the client page's words. No test read a policy line of the file's card, or a
  line of the client page as rendered, that cites two waivers, and no case of `before-start.fixture.json` had a second
  waiver of a component outside the pack.
  - Card: one test with two waivers that each removed a component, for the version in force and the one to come. Client
    page: one test with three waivers, one removing a component, one the days before our start, one both, so that the two
    lists of clauses differ, again for both versions.
  - Three cases more in `before-start.fixture.json` (32), held to the loader and `rules.claims` as the others. Where the
    pack computes the €40 but not the contractual indemnity, the waiver that removed only the latter is not cited for the
    €40; it is cited when nothing is left to claim, also when the pack computed none of what was waived.
  - Mutants: 59 in the card, the client page and `claimPolicyApplied` (first clause only, last only, the other list's, the
    whole version's for the pack's components and the reverse, none, another separator). 19 passed every test on 7fd4cb9;
    all 59 are killed now.
- **Two sentences on the allocation lines' reads** (low). The docstring of the test and §22 said that the bad plan goes
  through the primary key. The verifier's plans show other indexes: every receivable account, then every posting, once per
  line. Both say so now; the figures and the conclusion stand.
- **`test_the_servicers_lines_are_read_by_their_kinds_whatever_the_correlation`** (low; identical on `main` but for the
  worker's role). On a database already used and analysed it failed at random: 1,600 to 3,344 reads of `bank_transfer` for
  the servicer's 5 transfers.
  - Cause, measured on stack B: the extra reads are all on `bank_transfer_account_amount_idx`, and planning makes them. A
    bare `EXPLAIN` of a join on the paying account counts them, and the nightly makes them each time it plans such a
    statement. To price the join, Postgres reads the lowest or highest paying account in that index, the only one led by
    it that is not partial, through up to 100 heap pages of rows no longer visible. The tests' rolled-back transfers have
    two random accounts, 5,000 rows each: when one of them sorts first or last, those rows are read.
  - Built on purpose, 40,000 rolled-back transfers of an account that sorts last, then an analyse: 7fd4cb9's test fails
    three times of three (9,495 to 9,545 reads); the new one passes from the same state (32).
  - The test now counts what the executed plans read (`explain_helpers.rows_read`, on the plans `explained` collects), for
    each of its bounds, not only the transfers', and first checks that every call's plans were logged. The bounds are
    unchanged. Both counts taken in one transaction, ten times, with and without a read that is not keyed: the new one
    plus the entries planning read on that index is the old one, to the row.
  - Reads that are not keyed still fail it. 13 changes planted in the installed functions, each run under the old count and
    the new: 11 fail both (the transfers in flight, those not filed or whose payee's name is checked, the duplicates and
    the lines citing one of our references, each no longer read by its key; two tables of « Débits et retours »; the
    bodies before M2c-7f-1 of `run_payment_checks`, `debit_queue` and `apply_bank_bookings`). The other two, the bodies
    before M2c-7f-1 of `run_transfer_checks` and `transfers_in_flight`, stay within the bounds under both counts: that
    slice also bound the indexes to their keys.
  - The nightly's reads were right, and planning costs a bounded read of an index's end: nothing changes in the product.
- **`test_the_allocation_lines_check_reads_per_line`, again** (low). §22's fix holds the plan, not the count: the plans read
  60 rows of each table every time, while `pg_stat_xact` gave 62 to 93 of the ledger's, and the test failed in one run of
  this round, right after an analyse. Planning reads the ends of `ledger_posting_balance_idx` and of `ledger_account`'s
  primary key.
  - Built on purpose, 30,000 rolled-back postings of an account that sorts last: §22's test fails three times of three
    (9,694 to 9,761); the new one reads 60.
  - Every test of the file now counts by `rows_read`, as the superuser that `explained` needs, with the statements run as
    postgres. The other tests' counts are the same as before, to the row.
- **`test_tape_facts_are_read_per_staged_fact`** (low; identical on `main`). It failed in this round's first run on a fresh
  database: 900 rows of `account` for 60 files, bound 890. The test boarded its files, then updated them to name their
  batch; the first version of each stays until the transaction ends, so the six lookups by key per file returned twelve
  entries. The batch's files add one, two or three entries each, as Postgres reads them by the batch's index, the
  portfolio's or both: 780, 840 or 900. All those reads are keyed.
  - The files are now written with their batch: one version each, 420 or 480 entries. The bound goes from 14 per file to 8
    (530).
- **Reads that are not keyed**, planted in the functions that file's tests measure: ten, all of them fail it (the
  accounts, the postings, the ownership periods and the files of an allocation line; the ledger accounts, the entries and
  the titles of the engine's guard; on a tape, the notice looked up per acceleration, the files matched by text, a file
  read once more per fact).
- **To carry when stacking:** M3b-2, M3b-3 and M3b-4 take the three cases and the tests with this branch; their own
  consumer or loan lines that cite waivers need the same cases.
- **Runs:** pytest 2395 passed, 7 expected failures, `test_vat_pack_review_tripwire` failing by design; golden 46 cases,
  0 gaps, and `check --base origin/main`; rule packs check; ruff, mypy, eslint, tsc; vitest 916; migration order. The
  database files changed, on a fresh reset: 31 passed (`test_calc_facts_reads`, `test_close_out_reads`, and
  `test_debit_bookings_batch_rules`, which shares `explain_helpers.py`); the first two again on the same database,
  analysed: 28 passed; the first, five times more, each after an analyse: 6 passed each time. Not run again, as only
  tests and docs changed: pgTAP, the types, the whole integration step (§22), the E2E suite and the 50k runs (§21).

## 24. As built: the verifier's fifth round (2026-12-28)

Two lows, one in tests and one in a text, both fixed (ADR-0015, the « brought down » block). No product code, no
migration.

- **The clauses of the two kinds of removal** (low). A waiver from origin removes a component, or only the days before our
  start, and each removal cites the waivers that made it. The code does so, but no test of the file's card as rendered had
  a waiver of each kind together, and in the tests of §23 the version in force and the one to come had the same waivers.
  - Six cases more in `before-start.fixture.json` (38), held to the loader and `rules.claims` as the others. One waiver
    removes the days and another a component; one removes everything claimed and another the days, with a later version;
    one removes both components the pack computes; one removes a component from a version that claims nothing before our
    start; one removes the days of a version that claims nothing; one removes and leaves only components the pack does not
    compute, where « restant » is not said.
  - On both pages, §23's test gets a waiver recorded between the two versions, which reaches the one in force only, and
    the card's one more that removes only the days. A new test on each page has four versions that the waivers lower
    differently: what the page says of a version to come is what it says of it once in force.
  - Mutants: 32 in what prints these clauses (the two lists mixed; one version given what the waivers removed from
    another, or their clauses; a removed component dropped; « restant » said of one not named). 24 passed every test on
    24b5da4; all 32 are killed now, §23's 59 as well. Of the verifier's two other sets, 63 of 66 are killed; the other
    three change no output here: the days' clauses joined to a component's (that line is printed only when no waiver
    removed the days), the order of two ends of a line that need three components (the pack computes two), a filter of
    waivers already filtered.
- **The fourth round's first line in ADR-0015** (low). It said that the two pages « could cite one waiver of several ». They
  never did (§23): only the tests were missing. The line says so now.
- **To carry when stacking:** M3b-2, M3b-3 and M3b-4 take the six cases and the tests with this branch.
- **Runs:** pytest 2401 passed, 7 expected failures, `test_vat_pack_review_tripwire` failing by design; golden 46 cases,
  0 gaps, and `check --base origin/main`; rule packs check; ruff, mypy, eslint, tsc; vitest 924; migration order. Not run
  again, as only tests and docs changed, and no database or E2E test: pgTAP, the types, the integration step (§22, §23),
  the E2E suite and the 50k runs (§21).

## 25. As built: the verifier's sixth round (2026-12-28)

One low, in a test, fixed (ADR-0015, the « brought down » block). No product code, no migration.

- **The days before our start, each version's own** (low). The client page says of each version whether it claims the days
  before our start (`pre_cutoff`). It says it rightly. But in §24's test of four versions none claimed them once the
  waivers applied, and no other test of the page as rendered read the lines of two versions that differ on it
  (`accessories.test.ts` reads the words of such versions, not which version's the page prints).
  - The last of the four versions now claims the penalties from their legal start, and no waiver removes those days from
    it: its line says so, those of the three others say « seuls les montants déclarés par le cédant ».
  - Mutants: each field a version's line prints, taken from another version, on the card and on the client page (66). Six
    passed every test on 37af359, all six on this field; all 66 are killed now. So are §24's 32, and 16 more that take a
    field of the version in force or to come from the first or the last row recorded, or as recorded before the waivers.
  - The file's card is not concerned: its policy lines do not print this field (« Avant la date de reprise » is said once,
    from the version in force at our start, §19).
- **To carry when stacking:** M3b-2, M3b-3 and M3b-4 take this test with the branch.
- **Runs:** pytest 2401 passed, 7 expected failures, `test_vat_pack_review_tripwire` failing by design; golden 46 cases,
  0 gaps, and `check --base origin/main`; rule packs check; ruff, mypy, eslint, tsc; vitest 924; migration order. Not run
  again, as only a test and docs changed, and no database or E2E test: pgTAP, the types, the integration step (§22, §23),
  the E2E suite and the 50k runs (§21).

## 26. As built: the verifier's seventh round (2026-12-28)

One low, in the texts of these rounds, fixed (ADR-0015, the « brought down » block). No product code, no migration.

- **What the tests had before each round** (low). §25, the ADR, PROGRESS and the commit message said that no test read two
  versions that differ on the days before our start. The random chains of `accessories.test.ts` do: they hold the client
  page's words on those days to the file's card's. What no test held is which version's choice of those days the page
  prints.
  - The same check on the earlier rounds, each on the head it describes, with what every test makes the two pages print
    written to a log, found three first lines that said as much too widely:
    - §22 (3c39991): the random chains print lines that cite two waivers, and read the components, not the clauses;
    - §23 (7fd4cb9): two cases of `before-start.fixture.json` render the file's card with a policy line that cites two
      waivers, and read another line;
    - §24 (24b5da4): `card.test.ts` and the random chains have a waiver of each kind together; the card as rendered had
      none.
  - These sentences, in each text and in two tests' comments, now say what was not read or checked. Its last check
    narrowed two of them once more: the fourth round's (§23, the ADR and one comment), as on 7fd4cb9 a test of the client
    page as rendered already had two waivers, each cited on its own line; and this section's, as on 37af359 tests already
    held whose words the page prints for each version.
  - The new wordings, held to a change planted on each head: a version to come given the days of the one in force on the
    client page (37af359), one clause of two for the days (3c39991) or on the card's policy line (7fd4cb9), the days'
    clauses added to that line (24b5da4). Each passes the web tests of its head; all four fail here.
- **To carry when stacking:** M3b-2, M3b-3 and M3b-4 take these texts with the branch.
- **Runs:** pytest 2401 passed, 7 expected failures, `test_vat_pack_review_tripwire` failing by design; golden 46 cases,
  0 gaps, and `check --base origin/main`; rule packs check; ruff, mypy, eslint, tsc; vitest 924; migration order. Not run
  again, as only texts and two comments of tests changed: pgTAP, the types, the integration step (§22, §23), the E2E suite
  and the 50k runs (§21).

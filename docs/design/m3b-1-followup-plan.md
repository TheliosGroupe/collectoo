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
booking date and its value date. This claims less, and it matches `private.encaissement_date = least(booking, value)`
(founder #2, OQ-36). It applies to every pack, B2B included.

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

**The mapping** (pure functions `facts.payment_day`, `engine_db.allocation_day`, `engine_db.cash_days`):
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
  OQ-62). » Loader notes follow the replay's notes in the summary row. A désimputed payment (live no day) is not noted.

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

# ruff: noqa: E501 - SQL fixtures read better unwrapped
"""M2c-7f-3 (needs `make up`; plan docs/design/m2c-7f-plan.md §9; ADR-0014 « M2c-7f-3 »): the carried items that two
sessions reach.
- MB-1: an old « Tutelle ou curatelle » row (recorded before 7d-1, still to qualify: it ends nothing) qualified as a
  tutelle by another session while the allocation job runs — after its read of the files (its gate read), before its
  post — holds the payment received after its effective date: the post refuses it (LG006: private.post_allocations'
  backstop, the end known after the job's stamp), nothing is allocated, and the job's next run holds it
  client_mandate_ended at its gate (C. civ. 2003). Before 7f-3 the backstop compared the row's own recording with the
  payment's match, both earlier, and the payment was allocated.
- Item 5: two sessions creating the same pooled ledger account at once (released together by a third session's
  rolled-back insert of it) — each posts its entry on the one account; neither raises unique_violation on
  ledger_account_pooled_key_uq (before 7f-3 it was no arbiter of ledger_post_set's insert, so the session second to
  that index failed instead of finding the account)."""

from __future__ import annotations

import random
import threading
import time
import uuid
from datetime import timedelta
from typing import Any

import psycopg
import pytest
from allocation_helpers import File, Item, allocations, create_file, credit, state
from explain_helpers import ADMIN
from integration_helpers import DB, as_user, one, storage
from reconciliation_helpers import pay
from remittance_helpers import recent_business_day, remittance_tenant, staff
from test_client_payments_integration import _evidence
from test_close_out_reads_integration import _plans

from collectoo_worker.jobs import allocation
from collectoo_worker.synth.ids import iban_fr

pytestmark = pytest.mark.integration


def _old_tutelle(tenant: dict[str, Any], on: Any, evidence: str) -> str:
    """An old « Tutelle ou curatelle » row of the client, as recorded before 7d-1 (qualified_at null: no command writes
    one since, so the guard is set aside), recorded a month ago."""
    with psycopg.connect(ADMIN) as conn, conn.transaction():
        conn.execute(
            "alter table public.client_status_event disable trigger client_status_event_guard"
        )
        event = one(
            conn,
            """insert into public.client_status_event (organization_id, client_organization_id, kind, effective_date,
                 evidence_document_id, recorded_by, recorded_at, qualified_at)
               values (%s, %s, 'guardianship', %s, %s, %s, now() - interval '30 days', null) returning id""",
            (tenant["servicer"], tenant["client"], on, evidence, tenant["admin"]),
        )
        conn.execute(
            "alter table public.client_status_event enable always trigger client_status_event_guard"
        )
    return str(event)


def test_an_old_row_qualified_while_the_job_runs_holds_the_payment(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    tenant = remittance_tenant()
    f = create_file(tenant, File(f"Q-{uuid.uuid4().hex[:8]}", "b2b", "Débiteur SARL",
                                 [Item("INV-1", {"principal": 40_000}, None)]))  # fmt: skip
    day = recent_business_day()
    evidence = _evidence(tenant, "client_status_evidence")
    old = _old_tutelle(tenant, day - timedelta(days=2), evidence)
    sid = pay(tenant, storage(), [credit(40_000, rf=f.rf)], prefix=f"Q{uuid.uuid4().hex[:5].upper()}", start=day,
              days=1, allocate=False)  # fmt: skip
    with psycopg.connect(DB) as conn:
        payment = str(
            one(
                conn,
                """select p.id from public.payment p join public.bank_transaction t on t.id = p.bank_transaction_id
                   where t.statement_id = %s""",
                (sid,),
            )
        )
    # the old row ends nothing (still to qualify): the payment, received after its effective date, is gated ready
    assert state(payment) == ("matched", None)

    qualified: list[Any] = []
    load_policies = allocation.load_policies

    def qualify_then_load(conn: psycopg.Connection[Any], org: str) -> Any:
        # (between the job's read of its files — its gate read — and its post) another session: « Préciser : tutelle
        # ou curatelle » → tutelle, committed
        qualified.append(
            staff(
                tenant,
                "select public.qualify_protection_event(%s, %s, 'guardianship', %s)",
                str(uuid.uuid4()),
                old,
                evidence,
                user=tenant["admin"],
            )
        )
        return load_policies(conn, org)

    monkeypatch.setattr(allocation, "load_policies", qualify_then_load)
    with (
        psycopg.connect(DB) as job,
        pytest.raises(psycopg.DatabaseError, match="may not be allocated on this file now"),
        job.transaction(),
    ):
        # (LG006: the ledger's own SQLSTATE, a DatabaseError to psycopg)
        allocation.run_allocate(job, {"organization_id": str(tenant["servicer"])})
    monkeypatch.undo()
    assert qualified and qualified[0]["kind"] == "guardianship", qualified
    assert allocations(payment) == []
    assert state(payment) == ("matched", None)
    # the job's next run reads the tutelle at its gate: the payment is held for ops (forwarded or restored)
    with psycopg.connect(DB) as conn, conn.transaction():
        allocation.run_allocate(conn, {"organization_id": str(tenant["servicer"])})
    assert state(payment) == ("matched", "client_mandate_ended")
    assert allocations(payment) == []


def _blocked_by(watch: psycopg.Connection[Any], pid: int) -> int:
    """How many sessions wait on a lock `pid` holds."""
    return int(
        one(
            watch,
            "select count(*) from pg_stat_activity where %s = any(pg_blocking_pids(pid))",
            (pid,),
        )
    )


def _ready_payment(tenant: dict[str, Any], amount: int) -> str:
    """A file of the client owing `amount`, and a payment of it received today, matched (not allocated)."""
    f = create_file(tenant, File(f"W-{uuid.uuid4().hex[:8]}", "b2b", "Débiteur SARL",
                                 [Item("INV-1", {"principal": amount}, None)]))  # fmt: skip
    sid = pay(tenant, storage(), [credit(amount, rf=f.rf)], prefix=f"W{uuid.uuid4().hex[:5].upper()}",
              start=recent_business_day(), days=1, allocate=False)  # fmt: skip
    with psycopg.connect(DB) as conn:
        return str(
            one(
                conn,
                """select p.id from public.payment p join public.bank_transaction t on t.id = p.bank_transaction_id
                   where t.statement_id = %s""",
                (sid,),
            )
        )


def _end_left_open(
    q: psycopg.Connection[Any], tenant: dict[str, Any], command: str, evidence: str
) -> Any:
    """In `q`, begun and left open: the command that stamps an end of the client's mandate, effective two days before
    the payment — « Préciser : tutelle ou curatelle » of an old row as a tutelle, or « Enregistrer un événement » of a
    death (as the admin at aal2). Its stamp (the qualification row's, or the event's recording)."""
    on = recent_business_day() - timedelta(days=2)
    q.execute("begin")
    if command == "qualify":
        old = _old_tutelle(tenant, on, evidence)
        as_user(q, str(tenant["admin"]), "aal2")
        q.execute(
            "select public.qualify_protection_event(%s, %s, 'guardianship', %s)",
            (str(uuid.uuid4()), old, evidence),
        )
        return one(
            q,
            "select recorded_at from public.client_status_event_qualification where event_id = %s",
            (old,),
        )
    as_user(q, str(tenant["admin"]), "aal2")
    event = one(
        q,
        "select public.record_client_status_event(%s, %s, 'death', %s, %s, 'Décès (test)')",
        (str(uuid.uuid4()), tenant["client"], on, evidence),
    )
    return one(
        q,
        "select recorded_at from public.client_status_event where id = %s",
        (event["client_status_event_id"],),
    )


def _job_beside(
    monkeypatch: pytest.MonkeyPatch, q: psycopg.Connection[Any], org: str
) -> dict[str, Any]:
    """The allocation job in a thread while `q` is open; `q` committed when the job waits on one of its locks (the
    stamp's barrier), or else by the job itself between its read of the files and its post (load_policies: the code
    before the review fix, which never waited). What happened."""
    gate = threading.Lock()
    done: dict[str, Any] = {}
    q_pid = int(one(q, "select pg_backend_pid()"))

    def commit_q() -> None:
        with gate:
            if "committed" not in done:
                q.execute("commit")
                done["committed"] = time.monotonic()

    load_policies = allocation.load_policies

    def commit_then_load(conn: psycopg.Connection[Any], org: str) -> Any:
        done.setdefault("hook", "commit" if "committed" not in done else "already committed")
        commit_q()
        return load_policies(conn, org)

    def job() -> None:
        try:
            with psycopg.connect(DB) as conn, conn.transaction():
                done["summary"] = allocation.run_allocate(conn, {"organization_id": org})
                done["stamp"] = one(conn, "select read_at from pg_temp._alloc_gate")
        except psycopg.Error as exc:  # reported by the caller
            done["error"] = exc

    monkeypatch.setattr(allocation, "load_policies", commit_then_load)
    try:
        worker = threading.Thread(target=job)
        worker.start()
        with psycopg.connect(DB, autocommit=True) as watch:
            for _ in range(500):
                if _blocked_by(watch, q_pid) or not worker.is_alive():
                    break
                time.sleep(0.02)
            done["waited"] = _blocked_by(watch, q_pid)
        commit_q()  # while the job waits on its lock (or after the job, on the code before)
        worker.join(60)
    finally:
        monkeypatch.undo()
    return done


@pytest.mark.parametrize("command", ["qualify", "record"])
def test_an_end_stamped_before_the_jobs_stamp_and_committed_after_its_read_holds_the_payment(
    monkeypatch: pytest.MonkeyPatch, command: str
) -> None:
    """(M2c-7f-3 review round 1, MB1-WINDOW-NO-BACKSTOP) The window the stamp alone left: an end whose own timestamp
    (the qualification's row, or a new event's recording, clock_timestamp() at its insert) is taken before the job's
    stamp but whose command commits after the job's read of its files. Neither check caught it: the read could not see
    the uncommitted row, and the backstop's « known after the stamp » was false. Now each command takes the servicer's
    client_events: lock exclusively before it stamps its row (held to its commit) and the job's stamp
    (private.allocation_stamp) passes the same lock shared: the stamp waits for the command's commit, the job's read
    sees the end and holds the payment client_mandate_ended (C. civ. 2003), nothing allocated, no error.
    - qualify: an old « Tutelle ou curatelle » row qualified as a tutelle (« Préciser : tutelle ou curatelle »);
    - record: a death recorded (« Enregistrer un événement »), effective before the payment.
    On the code before (the job never waits), the command is committed after load_files (the job's own hook, as the
    review's reproduction did): the old row's qualification is allocated (40,000), the death refused LG006 by H14."""
    tenant = remittance_tenant()
    evidence = _evidence(tenant, "client_status_evidence")
    payment = _ready_payment(tenant, 40_000)
    assert state(payment) == ("matched", None)
    q = psycopg.connect(DB)
    try:
        stamped = _end_left_open(q, tenant, command, evidence)
        done = _job_beside(monkeypatch, q, str(tenant["servicer"]))
    finally:
        if q.info.transaction_status != psycopg.pq.TransactionStatus.IDLE:
            q.execute("rollback")
        q.close()
    print(f"\n{command}: the job waited on the command's lock: {done.get('waited')}; hook {done.get('hook')}; "
          f"stamped {stamped}, job's stamp {done.get('stamp')}; {done.get('summary') or done.get('error')}")  # fmt: skip
    assert "error" not in done, done["error"]
    assert done["waited"] == 1, done  # the job's stamp waited for the command's commit
    assert done["hook"] == "already committed", done
    assert done["stamp"] > stamped, done
    assert allocations(payment) == []
    assert state(payment) == ("matched", "client_mandate_ended")


# Item 5 --------------------------------------------------------------------------------------------------------------
# each round a new dedicated account whose 5120 ledger account both sessions create at once. The race is the
# scheduler's: on the old conflict clause one round in six failed in the first measurement, one in twenty in the
# second, so twenty rounds miss the old clause in about 2.6 % of runs at the first rate ((5/6)^20) and up to about
# 36 % at the second ((19/20)^20) — the race shows the two sessions post, it is no reliable killer of the old clause;
# the arbiter test below is the deterministic one (it kills it on every run)
ROUNDS = 20


def _account(conn: psycopg.Connection[Any], org: str) -> str:
    """A new active dedicated account of the servicer (EUR): its 5120 ledger account does not exist yet."""
    return str(
        one(
            conn,
            """insert into public.bank_account (organization_id, purpose, iban, bic, currency, label, feed, opened_on)
               values (%s, 'client_funds', %s, 'TESTFRPPXXX', 'EUR', 'Fonds de tiers (course)', 'camt053',
                       current_date - 30) returning id""",
            (org, iban_fr(random.Random(uuid.uuid4().hex))),
        )
    )


def _cash_in(
    conn: psycopg.Connection[Any], org: str, account: str, statement: str, key: str
) -> Any:
    """A cash_in of 100 on the dedicated account (5120 / 4710) by private.ledger_post_set, in `conn`'s transaction."""
    conn.execute("select private.ledger_post_set_begin()")
    conn.execute(
        """insert into pg_temp._lps_entry (entry_no, organization_id, entry_type, effective_date, idempotency_key,
             source_type, source_id)
           values (1, %s, 'cash_in', private.paris_today(), %s, 'bank_statement', %s)""",
        (org, key, statement),
    )
    conn.execute(
        """insert into pg_temp._lps_line (entry_no, line_no, book, amount_minor, currency, bank_account_id) values
             (1, 1, 'client_money_cash', 100, 'EUR', %s), (1, 2, 'unallocated_payment', -100, 'EUR', null)""",
        (account,),
    )
    return conn.execute("select x.entry_id, x.created from private.ledger_post_set() x").fetchone()


def test_two_sessions_creating_one_pooled_account_find_it_once() -> None:
    tenant = remittance_tenant()
    org = str(tenant["servicer"])
    with psycopg.connect(ADMIN) as conn, conn.transaction():
        statement = str(uuid.uuid4())  # the source a cash_in names (no statement row is read)
        # the servicer's 4710 exists already (one cash_in on its own dedicated account): only the 5120 is new
        _cash_in(conn, org, str(tenant["bank"]), statement, f"cash_in:course-{uuid.uuid4().hex}")
    failures: list[str] = []
    for n in range(ROUNDS):
        with psycopg.connect(ADMIN) as conn, conn.transaction():
            account = _account(conn, org)
        results: dict[str, Any] = {}
        sessions = {name: psycopg.connect(ADMIN) for name in ("a", "b")}
        holder = psycopg.connect(ADMIN)
        try:
            # a third session holds the account's row, uncommitted: both sessions' inserts wait on it
            holder.execute("begin")
            holder.execute(
                """insert into public.ledger_account (organization_id, book, currency, bank_account_id)
                   values (%s, 'client_money_cash', 'EUR', %s)""",
                (org, account),
            )
            holder_pid = one(holder, "select pg_backend_pid()")

            def post(
                name: str,
                conn: psycopg.Connection[Any],
                account: str = account,
                n: int = n,
                results: dict[str, Any] = results,
            ) -> None:
                try:
                    with conn.transaction():
                        results[name] = _cash_in(conn, org, account, statement,
                                                 f"cash_in:course-{n}-{name}-{uuid.uuid4().hex}")  # fmt: skip
                except psycopg.Error as exc:  # reported below
                    results[name] = exc

            threads = [threading.Thread(target=post, args=(k, c)) for k, c in sessions.items()]
            for t in threads:
                t.start()
            with psycopg.connect(DB, autocommit=True) as watch:
                waiting = 0
                for _ in range(200):
                    waiting = int(
                        one(
                            watch,
                            """select count(*) from pg_stat_activity
                               where %s = any(pg_blocking_pids(pid))""",
                            (holder_pid,),
                        )
                    )
                    if waiting == 2:
                        break
                    time.sleep(0.02)
            assert waiting == 2, (n, waiting, results)
            holder.execute("rollback")  # both released together
            for t in threads:
                t.join(30)
        finally:
            holder.close()
            for c in sessions.values():
                c.close()
        with psycopg.connect(DB) as conn:
            accounts = int(
                one(
                    conn,
                    "select count(*) from public.ledger_account where bank_account_id = %s and book = 'client_money_cash'",
                    (account,),
                )
            )
            posted = int(
                one(
                    conn,
                    """select count(*) from public.ledger_posting p join public.ledger_account a on a.id = p.ledger_account_id
                       where a.bank_account_id = %s and a.book = 'client_money_cash'""",
                    (account,),
                )
            )
        bad = {k: str(v) for k, v in results.items() if isinstance(v, BaseException)}
        if bad or accounts != 1 or posted != 2:
            failures.append(f"round {n}: {bad} accounts={accounts} postings={posted}")
    print(
        f"\n{ROUNDS} rounds of two sessions creating one 5120 account at once: {failures or 'every one posted'}"
    )
    assert not failures, failures


def test_the_pooled_accounts_insert_takes_both_unique_indexes_as_its_arbiters() -> None:
    """The insert of ledger_post_set that creates a pooled account (its plan as auto_explain logs it): every unique
    index of ledger_account is an arbiter of its « do nothing », ledger_account_pooled_key_uq with
    ledger_account_pooled_uq — before 7f-3 only the latter, so a session second to the former raised instead."""
    tenant = remittance_tenant()
    org = str(tenant["servicer"])
    with psycopg.connect(ADMIN) as conn, conn.transaction(force_rollback=True):
        account = _account(conn, org)
        conn.execute("select private.ledger_post_set_begin()")
        conn.execute(
            """insert into pg_temp._lps_entry (entry_no, organization_id, entry_type, effective_date, idempotency_key,
                 source_type, source_id)
               values (1, %s, 'cash_in', private.paris_today(), %s, 'bank_statement', %s)""",
            (org, f"cash_in:arbiter-{uuid.uuid4().hex}", str(uuid.uuid4())),
        )
        conn.execute(
            """insert into pg_temp._lps_line (entry_no, line_no, book, amount_minor, currency, bank_account_id) values
                 (1, 1, 'client_money_cash', 100, 'EUR', %s), (1, 2, 'unallocated_payment', -100, 'EUR', null)""",
            (account,),
        )
        plans = _plans(conn, "select * from private.ledger_post_set()")
    # the pooled accounts' insert (the receivables' is the one on « book = 'debtor_receivable' »)
    pooled = [
        p for p in plans if "Insert on ledger_account" in p and "l.book <> 'debtor_receivable'" in p
    ]
    assert pooled, [p[:300] for p in plans if "Insert on ledger_account" in p]
    # its arbiters: those EXPLAIN names, or (no conflict target: « on conflict do nothing ») every unique index
    named = [line for p in pooled for line in p.split("\n") if "Conflict Arbiter Indexes:" in line]
    assert all("Conflict Resolution: NOTHING" in p for p in pooled), pooled
    with psycopg.connect(DB) as conn:
        unique = {
            str(r[0])
            for r in conn.execute(
                """select c.relname from pg_index i join pg_class c on c.oid = i.indexrelid
                   where i.indrelid = 'public.ledger_account'::regclass and i.indisunique and i.indimmediate"""
            ).fetchall()
        }
    arbiters = (
        {name.strip() for line in named for name in line.split(":", 1)[1].split(",")}
        if named
        else unique
    )
    print(f"\nthe pooled accounts' insert: arbiters {sorted(arbiters)}")
    assert {"ledger_account_pooled_uq", "ledger_account_pooled_key_uq"} <= arbiters, arbiters

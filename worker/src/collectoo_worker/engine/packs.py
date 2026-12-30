"""Rule packs as data (design docs/design/m3-calculation.md §7; plan docs/design/m3a-2-plan.md;
ADR-0005, ADR-0015 « Rule packs »). Pure: no I/O, no clock, no float.

A rule pack is a versioned YAML file
`worker/rule_packs/<claim_type>.<legal_regime>/<effective_from>.r<revision>.yaml` of schema
`rule-pack/1`. Its **vocabulary is code** (below and the JSON Schema `rule-pack-1.schema.json`): a
closed set of primitives, so an unknown key is an error and a new kind of rule is an engine change
with tests (§7.1).

`parse_text` reads one file and refuses it with every reason found (`RulePackInvalid`, each
`PackError` carrying the file, the path and the reason under a named code, `ERRORS`):

1. the YAML scan (§7.6 rule 2), before any value is read: a float, a sexagesimal number, an unquoted
   rate, a YAML 1.1 boolean word (`yes`, `on`…), an integer not written in plain decimal, a date
   that is not ISO `YYYY-MM-DD`, a key twice. A file the scan refuses is reported with every scan
   error and nothing else;
2. otherwise the JSON Schema (rule 1) and the semantic rules (rules 3-15 and the pack code), all
   together.

`check_set` adds the rules across the files of a directory (rule 13: file names, revision chains).

What a valid pack yields (`Pack`): its canonical content (the parse as JSON, dates as ISO strings),
`compute_sha256` (what the engine computes from: the content without its labels, references, open
questions, notes and revision, so that a correction of a reference never restates a file, §7.7.4)
and `document_sha256` (the file's bytes), the rate indices it reads and the components it posts.
"""

from __future__ import annotations

import contextlib
import copy
import hashlib
import json
import re
import uuid
from collections.abc import Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Any

import jsonschema
import yaml

from collectoo_worker.engine.rates import INDICES
from collectoo_worker.payments.allocation import Policy, PolicyError

SCHEMA_VERSION = "rule-pack/1"
#: private.rule_pack_version ids: uuid5(NAMESPACE,
#: "rule_pack_version:<pack>:<effective_from>:r<revision>")
NAMESPACE = uuid.UUID("0f6b7c1e-3a52-5d0e-8c41-6e2b9d7a4f13")
FILE_NAME = re.compile(r"^(?P<date>[0-9]{4}-[0-9]{2}-[0-9]{2})\.r(?P<rev>[1-9][0-9]*)\.yaml$")

# -- the vocabulary -------------------------------------------------------------------------------

#: public.claim_type (M0-14)
CLAIM_TYPES = frozenset(
    {
        "consumer_instalment_loan",
        "revolving_credit",
        "overdraft",
        "bnpl",
        "consumer_mortgage",
        "professional_loan",
        "b2b_invoice",
        "b2c_invoice",
        "rent",
        "private_loan",
        "judgment_debt",
    }
)
#: public.account.legal_regime (M0-14)
LEGAL_REGIMES = (
    "consumer_credit_pre_ccd2",
    "consumer_credit_ccd2",
    "consumer_mortgage",
    "professional_credit",
    "commercial_b2b",
    "consumer_b2c",
    "civil",
    "judgment",
)
CONSUMER_CREDIT = frozenset(
    {"consumer_credit_pre_ccd2", "consumer_credit_ccd2", "consumer_mortgage"}
)
CONSUMER_DEBTORS = CONSUMER_CREDIT | {"consumer_b2c"}
#: Capitalisation is refused for consumer credit and mortgage (Cass. 1re civ. 9 févr. 2012 and 20
#: avr. 2022, INT-06) and never enabled for B2B in v1 (OQ-55): design §7.6 rule 5.
NO_CAPITALISATION = CONSUMER_CREDIT | {"commercial_b2b"}

#: Components and their family (public.ledger_component: the boarding ones exist since M0, the
#: engine ones arrive with M3a-3, design §5.3). There is no `recovery_fee`: costs of recovery
#: without an enforceable title stay with the creditor (CPCE L111-8 al. 2, CPCE-09).
COMPONENTS: Mapping[str, str] = {
    "principal": "principal",
    # the seller's declared interest (EU 3.10): an opening, never engine-posted
    "accrued_interest": "interest",
    "other_balances": "unclassified",
    "balancing_line": "unclassified",
    "contractual_interest": "interest",
    "late_interest": "interest",
    "legal_interest": "interest",
    "late_penalty": "interest",
    "capitalised_interest": "interest",
    "statutory_indemnity": "indemnity",
    "b2b_flat_indemnity": "indemnity",
    "contractual_indemnity": "indemnity",
    "procedure_cost": "cost",
    "enforcement_cost": "cost",
}
OPENING_COMPONENTS = frozenset(
    {"principal", "accrued_interest", "other_balances", "balancing_line"}
)
#: What the engine may post per regime (design §5.3; INT-05 for consumer credit: L312-38 allows only
#: what L312-39 and L312-40 name, and « […] le remboursement des frais taxables […] », the taxable
#: costs on a title — not the enforcement costs of CPCE L111-8 al. 1, which no quoted text makes «
#: frais taxables »: design §7.5's whitelist, M3a-3 review round 1, COMPLIANCE OQ-100). Regimes
#: whose texts M3 has not read (mortgage L313-50/51, rents, private loans, judgments) get only the
#: enforcement cost (on a title), the row every other regime has.
_CONSUMER_CREDIT_POSTS = frozenset(
    {
        "contractual_interest",
        "late_interest",
        "statutory_indemnity",
        "procedure_cost",
    }
)
REGIME_WHITELIST: Mapping[str, frozenset[str]] = {
    "consumer_credit_pre_ccd2": _CONSUMER_CREDIT_POSTS,
    "consumer_credit_ccd2": _CONSUMER_CREDIT_POSTS,
    "consumer_mortgage": frozenset({"enforcement_cost"}),
    "professional_credit": frozenset(
        {
            "contractual_interest",
            "late_interest",
            "legal_interest",
            "capitalised_interest",
            "contractual_indemnity",
            "enforcement_cost",
        }
    ),
    "commercial_b2b": frozenset({"late_penalty", "b2b_flat_indemnity", "enforcement_cost"}),
    "consumer_b2c": frozenset({"legal_interest", "enforcement_cost"}),
    "civil": frozenset({"enforcement_cost"}),
    "judgment": frozenset({"enforcement_cost"}),
}
#: Indemnities a debtor owes only once put on notice (C. civ. 1231-5 al. 5; D312-16 through
#: L312-39's « sans préjudice de l'application de l'article 1231-5 »): design §7.6 rule 10.
NOTICE_INDEMNITIES = frozenset({"contractual_indemnity", "statutory_indemnity"})
#: D441-5 « […] est fixé à 40 euros. » (design §3.1: « 4 000 minor units, EUR only »).
FLAT_INDEMNITY_MINOR = 4000
#: Capitalisation covers contracts from this date only: ord. 2016-131 art. 9 keeps earlier contracts
#: under the old art. 1154, which is not encoded (design §3.1).
CAPITALISATION_CONTRACTS_FROM = "2016-10-01"
#: The events after which a limitation runs anew (`restart_after`), each named by a text design §3.1
#: quotes. An interruption « […] fait courir un nouveau délai de même durée que l'ancien. » (C. civ.
#: 2231, read on LibreJustice 2026-11-30, in force since 2008-06-19), so a restart is an
#: interruption: a prescription restarts only after its interrupting causes, an acknowledgement
#: (2240 « La reconnaissance par le débiteur du droit de celui contre lequel il prescrivait
#: interrompt le délai de prescription. ») or a court claim (2241 « La demande en justice, même en
#: référé, interrompt le délai de prescription ainsi que le délai de forclusion. »), never after a
#: mise en demeure, an opening or a judgment (review round 2). A forclusion's start moves after a
#: rescheduling, a plan or measures (C. conso R312-35; design §3.1, §7.5) and it runs anew after a
#: court claim (2241); an acknowledgement never touches it (C. civ. 2220).
PRESCRIPTION_RESTARTS = frozenset({"acknowledgement", "court_claim_filed"})
#: M3b-4 (plan docs/design/m3b-4-plan.md §3): a forclusion restarts only after R312-35's events; a
#: court claim interrupts it (C. civ. 2241, `interrupted_by`), it never restarts it.
FORCLUSION_RESTARTS = frozenset({"rescheduling", "surendettement_measures"})
#: What names a limitation line (M3b-1 review round 2, carried from M3b-2 so that PR #59's pack
#: migration is final when it merges; the verifier's lows on cb9cb7b fixed): `basis`, the texts that
#: state its period, and `scope_fr`, the claims it covers when not all. A text of the basis states
#: the line's period in its quote — « […] se prescrivent par cinq ans […] » (C. com. L110-4 I; C.
#: civ. 2224), « […] dans un délai d'un an […] » (C. postes et comm. électr. L34-2 al. 2), « […] se
#: prescrit par deux ans. » (C. conso L218-2), « […] dans les deux ans […] » (C. conso R312-35),
#: each read on LibreJustice 2026-12-01 — never an interruption's text (C. civ. 2240 « La
#: reconnaissance […] interrompt le délai de prescription. » states none). The schema's periods are
#: whole years (`P<n>Y`); a text states one by its number, in words or digits, then « an » or « ans
#: », at word boundaries (« vingt-deux ans » is not « deux ans »). The words below cover the periods
#: the packs and fixtures use (one, two, five years) and the others to ten, twenty and thirty; any
#: other period is matched in digits only, until its words are added here with a test.
PERIOD_WORDS: Mapping[int, str] = {
    1: "un",
    2: "deux",
    3: "trois",
    4: "quatre",
    5: "cinq",
    6: "six",
    7: "sept",
    8: "huit",
    9: "neuf",
    10: "dix",
    20: "vingt",
    30: "trente",
}
#: A scope is printed after the period, as the complement of « prescription » or « forclusion »
#: (« prescription d'un an des prestations de communications électroniques d'un opérateur »): it
#: opens with the preposition that makes it one, « de » (or its forms « des », « du », « d' ») or
#: « pour » (C. conso L218-2 « […] pour les biens ou les services […] »), and names a class of
#: claims — a preposition or article, a noun and what qualifies it: three words or more (« des », «
#: un an » name nothing) — never the period again (the line's `period`, printed before it).
SCOPE_OPENERS = frozenset({"de", "des", "du", "pour"})
SCOPE_ELIDED_OPENER = "d'"
SCOPE_MIN_WORDS = 3
#: The contract's indemnity clause and its percentage (design §7.4): « Lorsque le contrat stipule
#: que celui qui manquera de l'exécuter paiera une certaine somme à titre de dommages et intérêts,
#: il ne peut être alloué à l'autre partie une somme plus forte ni moindre. » (C. civ. 1231-5 al. 1,
#: read on LibreJustice 2026-11-30, in force since 2016-10-01). The indemnity exists only by that
#: clause, in evidence, and is the sum it stipulates: never a figure the pack fixes (review round
#: 2).
CONTRACTUAL_INDEMNITY_CLAUSE = "contract_terms.contractual_indemnity"
CONTRACTUAL_INDEMNITY_PERCENT = "contract_terms.contractual_indemnity.percent"
#: The families a contractual indemnity's base may hold: principal and échu interest (design §3.3
#: #1 « Percentage-charge bases […] may include échu interest »; §7.4 `base: [principal,
#: contractual_interest]`), the seller's declared interest (`accrued_interest`) and capitalised
#: interest included; never the indemnity itself, another indemnity, a cost or the seller's
#: unclassified openings (review round 3). Reading the base from the clause instead (design §5.2
#: `contractual_indemnity {percent, base[]}`) is founder question 5 (plan §6).
CONTRACTUAL_INDEMNITY_BASE_FAMILIES = frozenset({"principal", "interest"})
DAY_COUNTS_360 = frozenset({"ACT/360", "30/360", "30E/360"})
#: The regimes whose debtors are professionals, whom a collective proceeding can reach: every
#: computed interest stream of their packs stops at the opening judgment (C. com. L622-28 « Le
#: jugement d'ouverture arrête le cours des intérêts légaux et conventionnels, ainsi que de tous
#: intérêts de retard et majorations […] »; L641-3 for a liquidation). M3b-1 (ADR-0015 « Left open
#: », LR-5); the consumer regimes' stops (L722-14) come with their packs.
OPENING_STOP_REGIMES = frozenset({"commercial_b2b", "professional_credit"})
#: The statutory constants of a B2B pack (M3b-1, new:statutory-constants), each its text's:
#: penalties « […] exigibles le jour suivant la date de règlement figurant sur la facture […] »
#: (L441-10 II: the first day is the day after the due date); the €40 « […] due au créancier dans le
#: cas où les sommes dues sont réglées après cette date » (L441-10 II: owed the day after); « […] se
#: prescrivent par cinq ans […] » (C. com. L110-4 I; C. civ. 2224).
B2B_FIRST_DAY_OFFSET = 1
B2B_FLAT_INDEMNITY_OFFSET_DAYS = 1
B2B_PRESCRIPTION = "P5Y"
#: The B2B prescriptions, each with its text (M3b-1 review round 2): period → (the path of the text
#: that states it on LibreJustice, the anchors it runs from — None: any). L110-4 I's five years «
#: […] si elles ne sont pas soumises à des prescriptions spéciales plus courtes. »; C. postes et
#: comm. électr. L34-2 al. 2's one year « […] au profit de l'usager, pour les sommes dues en
#: paiement des prestations de communications électroniques d'un opérateur […] », its professional
#: customers too (Cass. com. 4 déc. 2024, 23-18.743), « […] dans un délai d'un an courant à compter
#: de la date de leur exigibilité. »: from the due date.
B2B_PRESCRIPTIONS: Mapping[str, tuple[str, tuple[str, ...] | None]] = {
    B2B_PRESCRIPTION: ("code-de-commerce/l110-4", None),
    "P1Y": ("code-des-postes-et-des-communications-electroniques/l34-2", ("item.due_date",)),
}
#: The B2C prescriptions (M3b-2, plan docs/design/m3b-2-plan.md §1-§3): period → (the path of the
#: text that states it, the anchors the line may run from). « L'action des professionnels, pour les
#: biens ou les services qu'ils fournissent aux consommateurs, se prescrit par deux ans. » (C. conso
#: L218-2), from « […] la date de la connaissance des faits qui permet au professionnel d'exercer
#: son action, laquelle peut être caractérisée par l'achèvement des travaux ou l'exécution des
#: prestations. » (Cass. 1re civ. 19 mai 2021, 20-12.520, pt 7; in that case the court kept the
#: invoice's issue date, pt 11): the file holds neither that knowledge nor a performance date, so a
#: line runs from the item's issue or due date, the earlier (OQ-104, « à vérifier »); one year
#: « […] à compter de la date de leur exigibilité. » for the sums due for an operator's electronic
#: communications services (C. postes et comm. électr. L34-2 al. 2): from the due date.
B2C_PRESCRIPTIONS: Mapping[str, tuple[str, frozenset[str], tuple[str, ...] | None]] = {
    "P2Y": (
        "code-de-la-consommation/l218-2",
        frozenset({"item.issue_date", "item.due_date"}),
        None,
    ),
    "P1Y": (
        "code-des-postes-et-des-communications-electroniques/l34-2",
        frozenset({"item.due_date"}),
        ("item.due_date",),
    ),
}
#: A B2C stream's rate (M3b-2 review round 1, LAW-1): C. civ. 1231-6 grants « l'intérêt au taux
#: légal », and « Il comprend un taux applicable lorsque le créancier est une personne physique
#: n'agissant pas pour des besoins professionnels et un taux applicable dans tous les autres cas. »
#: (CMF L313-2 al. 2), « Il est calculé semestriellement […] » (al. 3): the creditor's category at
#: each day, per semester — never one category for every creditor, never another index.
B2C_LEGAL_RATE: Mapping[str, str] = {
    "index": "legal_rate",
    "category": "creditor",
    "per": "semester",
}
#: The packs whose limitation lines are all prescriptions (M3b-2 review round 1, LAW-6): their texts
#: state one — C. com. L110-4 I « […] se prescrivent par cinq ans […] », C. conso L218-2 « […] se
#: prescrit par deux ans. », C. postes et comm. électr. L34-2 al. 2 « La prescription est acquise
#: […] » —, so a line declared a forclusion would escape their periods and anchors.
PRESCRIPTION_ONLY_REGIMES = frozenset({"commercial_b2b", "consumer_b2c"})
#: L34-2's year, as the engine counts it, is interrupted by a court claim only and never restarts
#: after anything else (M3b-2 review round 1, ENG-4): « […] la prescription ainsi que le délai pour
#: agir sont interrompus par une citation en justice, même en référé, un commandement ou une saisie
#: signifiés à celui qu'on veut empêcher de prescrire et que cette énumération est limitative […] »
#: (Cass. 2e civ. 14 mai 2009, 08-17.063, under C. civ. 2244 in its version then in force); whether
#: an acknowledgement (C. civ. 2240) interrupts it today is OQ-105, whose conservative default (it
#: does not) claims less.
ONE_YEAR_INTERRUPTIONS = frozenset({"court_claim_filed"})
#: The text a consumer debtor's admissibility stop cites (M3b-2 review round 1, LAW-7).
L722_14_TEXT = "code-de-la-consommation/l722-14"
#: L441-10 II's rates (M3b-1 review round 1, LM-3): « […] ce taux est égal au taux d'intérêt
#: appliqué par la Banque centrale européenne à son opération de refinancement la plus récente
#: majoré de 10 points de pourcentage. […] le taux en vigueur au 1er janvier […] au 1er juillet […]
#: » (no clause); « […] qui ne peut toutefois fixer un taux inférieur à trois fois le taux d'intérêt
#: légal […] » (the floor, per semester as the legal rate is); « inconnue »: the lower of the two
#: (OQ-54's conservative default, design §2.2 #5).
B2B_NO_CLAUSE_RATE: dict[str, str] = {
    "index": "ecb_mro",
    "fixing": "semester_start",
    "plus_pp": "10",
}
B2B_FLOOR_RATE: dict[str, str] = {
    "index": "legal_rate",
    "category": "creditor",
    "times": "3",
    "per": "semester",
}
#: The allocation keys a pack may set (design §8.6; payments.allocation.Policy): none can order
#: principal before interest (C. civ. 1343-1, LG006).
#: The loan regimes (M3b-3): an acceleration reads its notice; the capital not yet due is held.
LOAN_REGIMES = frozenset({"professional_credit"}) | CONSUMER_CREDIT
#: Cass. 1re civ. 3 juin 2015: a notice that states the delay, expired before the acceleration.
ACCELERATION_REQUIRES: Mapping[str, str] = {
    "notice_event": "formal_notice",
    "with": "regularisation_days",
    "expired_before": "acceleration",
}
#: C. com. L622-28's loan exception as the pack builds it: a year or more, the contract rate on the
#: capital, in sauvegarde and redressement — liquidation hors calcul and the late margin not
#: computed are the conservative defaults (OQ-58; review round 1, LAW-1, LAW-2), never the text's
#: rule.
OPENING_KEEP_KINDS = frozenset({"sauvegarde", "redressement"})
OPENING_KEEP_TERM = "P1Y"
OPENING_KEEP_RATE: Mapping[str, str] = {"term": "contract_terms.contract_rate_percent"}
#: C. com. L110-4 I's five years for a professional loan (M3b-3), from the earlier of the first
#: unpaid instalment and the acceleration (OQ-107; review round 1, VAL-1).
PROFESSIONAL_PRESCRIPTION = "P5Y"
PROFESSIONAL_PRESCRIPTION_FROM = ("first_unregularised_incident_computed", "acceleration")
#: M3b-4 (plan docs/design/m3b-4-plan.md §1, §3): the consumer instalment loan's regimes and
#: R312-35's forclusion, read on LibreJustice on 2026-12-12 (versions 2016-07-01 → 2019-12-31 and
#: from 2020-01-01, the same words but the court's name): « Les actions en paiement engagées devant
#: lui à l'occasion de la défaillance de l'emprunteur doivent être formées dans les deux ans de
#: l'événement qui leur a donné naissance à peine de forclusion. » — for an instalment loan, « le
#: non-paiement des sommes dues à la suite de la résiliation du contrat ou de son terme » or « ou le
#: premier incident de paiement non régularisé » (the two anchors, the earlier), its start moving «
#: […] après le premier aménagement ou rééchelonnement conclu entre les intéressés ou après adoption
#: du plan conventionnel de redressement […] ou après décision de la commission imposant les mesures
#: […] ou la décision du juge de l'exécution homologuant les mesures […] » (the two restarts).
CONSUMER_INSTALMENT_REGIMES = frozenset({"consumer_credit_pre_ccd2", "consumer_credit_ccd2"})
CONSUMER_FORCLUSION = "P2Y"
CONSUMER_FORCLUSION_TEXT = "code-de-la-consommation/r312-35"
CONSUMER_FORCLUSION_ANCHORS = (
    "first_unregularised_incident_computed",
    "non_payment_after_termination",
)
CONSUMER_FORCLUSION_RESTARTS = ("rescheduling", "surendettement_measures")
#: Ord. n° 2025-880 du 3 septembre 2025, art. 99 (read 2026-12-12): « I. - La présente ordonnance
#: entre en vigueur le 20 novembre 2026. » · « Les contrats de crédit en cours au 20 novembre 2026
#: restent régis par les dispositions du code de la consommation et du code monétaire et financier
#: dans leur rédaction antérieure à l'entrée en vigueur de la présente ordonnance. » The pre-CCD2
#: pack covers contracts concluded before that day, the CCD2 pack those from it (boarding's
#: `ccd2_from`).
CCD2_FROM = "2026-11-20"
#: Ord. n° 2016-131 du 10 février 2016, art. 9 (read 2026-12-12): « Les contrats conclus avant
#: cette date demeurent soumis à la loi ancienne, y compris pour leurs effets légaux et pour les
#: dispositions d'ordre public. » — the pre-CCD2 pack covers contracts from 2016-10-01 (C. civ.
#: 1231-5 and 1343-2 as reformed; M3b-4 review round 1, LAW-7).
CONTRACT_LAW_FROM = "2016-10-01"
#: D312-16's indemnity is charged by the contract's clause (plan docs/design/m3b-4-plan.md §2.1).
D312_16_CLAUSE = "contract_terms.statutory_indemnity_clause"
#: Cass. 1re civ. 29 mai 2024, 23-12.904 (read 2026-12-12): « […] la clause qui prévoit la
#: résiliation de plein droit du contrat de prêt après une mise en demeure de régler une ou
#: plusieurs échéances impayées sans préavis d'une durée raisonnable, crée un déséquilibre
#: significatif entre les droits et obligations des parties au détriment du consommateur […] » — the
#: unfair-terms rule of consumer contracts. The engine never judges a delay « raisonnable » (OQ-61):
#: for these regimes each acceleration it counts carries the note `notice_delay_not_assessed` with
#: the notice's delay.
DELAY_NOT_ASSESSED_REGIMES = CONSUMER_CREDIT
ALLOCATION_KEYS = frozenset({"accessory_rank", "unclassified", "not_yet_due_capital", "ref"})
#: Keys that would state a version's validation, which only public.rule_pack_validation does (design
#: §7.6 rule 15).
STATUS_KEYS = frozenset({"status", "validated", "validated_by", "validated_on"})
RATE_KEYS = frozenset({"times", "plus_pp", "percent"})
#: What must hold a legal reference (design §7.1 « References »): every stream, stop, charge,
#: limitation, allocation, capitalisation, component, L313-3 step and event condition of a charge
#: (`unless: {event: …}`), and since M3b-1 (ADR-0015 LR-6) every `start`, `until` and
#: `hors_calcul_if` entry; every reference names the versions of its text that were read
#: (`versions_read`; a decision has one, its date).
_REF_REQUIRED = "names no legal reference (`ref`): every rule cites a text read, design §7.1"

#: Named errors: code → (design §7.6 rule, what it refuses). Rule 0: the pack code and rule ids.
ERRORS: Mapping[str, tuple[int, str]] = {
    "schema": (1, "JSON Schema rule-pack/1 (closed vocabulary)"),
    "yaml_syntax": (2, "not a YAML mapping"),
    "duplicate_key": (2, "a key twice in one mapping"),
    "float_scalar": (2, "a float"),
    "sexagesimal_scalar": (2, "a sexagesimal (base 60) number"),
    "integer_format": (2, "an integer not written in plain decimal"),
    "unquoted_percent": (2, "a rate that is not a quoted string"),
    "boolean_word": (2, "a YAML 1.1 boolean word other than true/false"),
    "non_iso_date": (2, "a date that is not ISO YYYY-MM-DD, or not a calendar date"),
    "yaml_anchor": (2, "an anchor, an alias or a merge key (a value written twice)"),
    "yaml_tag": (2, "a tag outside the YAML core schema"),
    "mapping_key": (2, "a mapping key that is not a plain string"),
    "reference_missing": (3, "a rule without a legal reference"),
    "reference_unresolved": (3, "a reference that names no entry of legal_references"),
    "reference_incomplete": (3, "a reference without its URL, read date or quote"),
    "versions_read_missing": (3, "a reference without the versions of its text that were read"),
    "open_question_unknown": (3, "an open question not in COMPLIANCE §9"),
    "interest_on_interest": (4, "an interest-family component in a stream base (C. civ. 1343-2)"),
    "base_bears_no_interest": (
        4,
        "a stream base naming a component a charge posts with `bears_interest: false`",
    ),
    "capitalisation_forbidden": (
        5,
        "capitalisation for consumer credit, mortgage or B2B v1 (INT-06); elsewhere, without"
        " the stop at an opening judgment (L622-28), the contract's clause (1343-2) or contracts"
        " from 2016-10-01 (ord. 2016-131 art. 9)",
    ),
    "component_unknown": (6, "a component outside the vocabulary"),
    "component_family": (6, "a component declared with another family"),
    "component_not_allowed": (6, "a component outside the regime's whitelist (INT-05)"),
    "recovery_fee": (6, "a recovery fee (CPCE L111-8 al. 2, CPCE-09)"),
    "cost_without_title": (6, "a cost component without `requires: enforceable_title`"),
    "cost_charge": (6, "a charge posting a cost (CPCE L111-8 al. 2; L312-38)"),
    "statutory_indemnity_amount": (
        6,
        "the D312-16 indemnity other than 8 % of the capital at the acceleration",
    ),
    "stream_multiplicity": (6, "a second stream accruing one interest component"),
    "opening_stop_missing": (
        6,
        "a computed interest stream of a professional debtor's pack without the stop at an opening"
        " judgment (C. com. L622-28)",
    ),
    "admissibility_stop_missing": (
        6,
        "a stream of a consumer debtor's pack without the stop at a surendettement admissibility"
        " (C. conso L722-14), by `stop` or `until`, citing that text",
    ),
    "indemnity_multiplicity": (
        6,
        "a second charge posting one indemnity (the €40, D312-16, the contract's indemnity)",
    ),
    "indemnity_frequency": (
        6,
        "an indemnity posted more often or at another time than its text states (the €40 once per"
        " late claim item, CJUE C-370/21; D312-16 once, at the acceleration) or than design §7.4"
        " posts the contract's (once, at the acceleration)",
    ),
    "flat_indemnity_regime": (7, "the €40 outside commercial_b2b"),
    "flat_indemnity_currency": (7, "the €40 in another currency than EUR"),
    "flat_indemnity_amount": (7, "the €40 other than 4 000 minor units (D441-5)"),
    "flat_indemnity_opening_bar": (
        7,
        "the €40 without its bar at an opening on or before the due date (C. com. L441-10 II)",
    ),
    "flat_indemnity_seller_included": (
        7,
        "the €40 without its skip when the seller already invoiced it (one per late item, OQ-56)",
    ),
    "flat_indemnity_dispute_hold": (
        7,
        "the €40 not held while the item is disputed (CJUE C-370/21 pt 26, OQ-56)",
    ),
    "statutory_constant": (
        7,
        "a B2B constant other than its text's: the first day, the €40's day, the prescription"
        " (five years, L110-4, or, for the sums due for an operator's electronic communications"
        " services, one year from the due date, C. postes et comm. électr. L34-2 — each citing"
        " its text), the no-clause rate (ECB + 10), the floor (three times legal), the unknown"
        " clause (the lower of both), the €40 bearing no penalty; a B2C prescription other than"
        " its text's (two years, C. conso L218-2, from the item's issue or due date; one year"
        " from the due date, C. postes et comm. électr. L34-2 — each citing its text); a B2C"
        " interest rate other than the legal rate of the creditor's category (CMF L313-2 al. 2);"
        " a B2B or B2C line declared a forclusion; L34-2's year interrupted or restarted by"
        " anything but a court claim (Cass. 2e civ. 14 mai 2009; OQ-105); a professional loan's"
        " prescription other than five years citing C. com. L110-4 (M3b-3); a consumer instalment"
        " loan's forclusion other than two years citing C. conso R312-35 (M3b-4)",
    ),
    "opening_keep_scope": (
        6,
        "L622-28's loan exception other than the pack's: a loan of a year or more, the contract"
        " rate on the capital; sauvegarde or redressement only and the late margin not computed —"
        " both conservative defaults (OQ-58; Cass. com. 9 sept. 2026, Cass. com. 16 juin 2021)",
    ),
    "liquidation_hors_calcul": (
        6,
        "a professional loan's pack without liquidation hors calcul, the conservative default"
        " (C. com. L641-3; Cass. com. 9 sept. 2026; OQ-58)",
    ),
    "late_fallback_condition": (
        6,
        "a loan pack's fallback for a contract without a late clause (C. civ. 1231-6) that is not"
        " `enabled_if_absent` exactly the late stream's `requires_one_of`: it would run beside"
        " the contract's late interest (review round 1, VAL-1)",
    ),
    "allocation_order": (8, "an allocation key that could order principal before interest"),
    "not_yet_due_capital": (
        8,
        "a loan pack that does not hold the capital not yet due until the acceleration (design"
        " §2.2 #17)",
    ),
    "l313_3_scope": (9, "an L313-3 step on a stream whose rate is not the legal rate"),
    "indemnity_without_notice": (10, "an indemnity without a notice event (C. civ. 1231-5 al. 5)"),
    "acceleration_notice_required": (
        10,
        "a loan pack's acceleration that does not read a notice with its delay, expired before it"
        " (Cass. 1re civ. 3 juin 2015; OQ-101; M3b-3)",
    ),
    "consumer_notice_start": (
        10,
        "a consumer's interest stream starting elsewhere than at a notice's receipt recorded with"
        " its document (C. civ. 1231-6, 1344; the contract's exigibility route not used, OQ-3)",
    ),
    "contractual_indemnity_clause": (
        10,
        "a contractual indemnity without the contract's clause (C. civ. 1231-5 al. 1)",
    ),
    "contractual_indemnity_amount": (
        10,
        "a contractual indemnity other than the clause's own percentage (C. civ. 1231-5 al. 1) of"
        " principal and échu interest (design §3.3 #1) at the acceleration",
    ),
    "forclusion_acknowledgement": (
        11,
        "a forclusion interrupted or restarted by an acknowledgement (C. civ. 2220)",
    ),
    "forclusion_restart": (
        11,
        "a forclusion restarting after an event R312-35 does not name (a court claim interrupts it,"
        " C. civ. 2241, never restarts it); a consumer instalment loan's without R312-35's two"
        " restarts (M3b-4)",
    ),
    "forclusion_anchors": (
        11,
        "a consumer instalment loan's forclusion running from other anchors than R312-35's two: the"
        " first unregularised incident and the non-payment after termination (M3b-4)",
    ),
    "forclusion_interruption": (
        11,
        "a consumer instalment loan's forclusion not interrupted by a court claim (C. civ. 2241:"
        " « La demande en justice, même en référé, interrompt le délai de prescription ainsi que le"
        " délai de forclusion. »; M3b-4 review round 2)",
    ),
    "forclusion_required": (
        11,
        "a consumer instalment loan's pack without exactly one forclusion (C. conso R312-35; M3b-4"
        " review round 1)",
    ),
    "consumer_hors_calcul": (
        3,
        "a consumer instalment loan's pack computing what it cannot: surendettement measures (C."
        " conso L733-1 2°, the payments imputed on the capital first) or a variable rate, which"
        " must be hors calcul (M3b-4 review round 1), the measures whatever their kind or flags"
        " (review round 2)",
    ),
    "ccd2_cut_off": (
        14,
        "a consumer credit pack whose coverage does not follow ord. 2025-880 art. 99: the pre-CCD2"
        " pack for contracts before 2026-11-20, the CCD2 pack from 2026-11-20; nor ord. 2016-131"
        " art. 9: the pre-CCD2 pack for contracts from 2016-10-01 (M3b-4)",
    ),
    "seller_skip": (
        6,
        "a charge's seller skip naming another component than its own, or the D312-16 indemnity"
        " without its seller skip (never charged twice; M3b-4)",
    ),
    "prescription_restart": (
        11,
        "a prescription restarting after an event that does not interrupt it (C. civ. 2240, 2241)",
    ),
    "limitation_basis": (
        11,
        "a line's `basis` (the texts its name gives) not led by its first reference, or naming a"
        " text it does not cite",
    ),
    "limitation_basis_period": (
        11,
        "a text of a line's `basis` whose quote does not state the line's period (« cinq ans »"
        " for P5Y, « un an » for P1Y)",
    ),
    "limitation_scope": (
        11,
        "a line's `scope_fr` (the claims its name gives) other than a whole-word span of the quote"
        " of a text of its basis (else its first reference), of three words or more, opening with"
        " de, des, du, d' or pour, the period not repeated",
    ),
    "consumer_360_basis": (12, "a 360-day basis for a consumer"),
    "index_unknown": (13, "a rate index that does not exist"),
    "revision_order": (13, "a revision whose predecessor is missing"),
    "file_name": (13, "a file whose name is not its pack and version"),
    "applies_by_missing": (14, "no applies_by or no transitional reference"),
    "status_in_yaml": (15, "a validation status in the YAML"),
    "pack_code": (0, "a pack code that names no claim type and regime"),
    "duplicate_rule_id": (0, "two rules with one id"),
}


# -- errors ---------------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class PackError:
    """One reason a pack file is refused."""

    code: str
    file: str
    path: str
    reason: str

    def __str__(self) -> str:
        return f"{self.file}: {self.path or '(root)'}: [{self.code}] {self.reason}"


class RulePackInvalid(ValueError):  # noqa: N818 - « a pack invalid », as RateTableError's peers
    """A rule pack refused, with every reason found."""

    def __init__(self, errors: Sequence[PackError]) -> None:
        self.errors = list(errors)
        super().__init__("\n".join(str(e) for e in self.errors))


Path_ = tuple[str | int, ...]


def render_path(path: Iterable[str | int]) -> str:
    out = ""
    for part in path:
        out += f"[{part}]" if isinstance(part, int) else (f".{part}" if out else str(part))
    return out


class _Errors:
    def __init__(self, file: str) -> None:
        self.file = file
        self.items: list[PackError] = []

    def add(self, code: str, path: Path_, reason: str) -> None:
        if code not in ERRORS:
            raise KeyError(code)
        self.items.append(PackError(code, self.file, render_path(path), reason))


# -- the pack -------------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Pack:
    """A validated pack version."""

    code: str
    claim_type: str
    legal_regime: str
    label_fr: str
    effective_from: date
    revision: int
    applies_by: str
    content: dict[str, Any]
    compute_sha256: str
    document_sha256: str
    indices: tuple[str, ...]
    components: tuple[str, ...]
    source_path: str  # worker/rule_packs/<pack>/<file>

    @property
    def key(self) -> tuple[str, date, int]:
        return (self.code, self.effective_from, self.revision)

    @property
    def version_id(self) -> uuid.UUID:
        return version_id(self.code, self.effective_from, self.revision)


def version_id(pack: str, effective_from: date, revision: int) -> uuid.UUID:
    return uuid.uuid5(
        NAMESPACE, f"rule_pack_version:{pack}:{effective_from.isoformat()}:r{revision}"
    )


def canonical(value: Any) -> Any:
    """The parse as JSON: dates as ISO strings, mappings and lists recursively (string keys)."""
    if isinstance(value, dict):
        return {str(k): canonical(v) for k, v in value.items()}
    if isinstance(value, list):
        return [canonical(v) for v in value]
    if isinstance(value, date):
        return value.isoformat()
    return value


def canonical_json(value: Any) -> str:
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"))


def sha256(text: str | bytes) -> str:
    data = text.encode("utf-8") if isinstance(text, str) else text
    return hashlib.sha256(data).hexdigest()


#: Not part of what the engine computes from (design §7.7.4): labels, references and their keys,
#: open questions, notes, the revision (knowledge time); a limitation line's name (`basis`, its
#: texts' keys, and `scope_fr`, a label: M3b-1 review round 2).
_NON_COMPUTE_TOP = frozenset({"revision", "label_fr", "legal_references", "transitional_ref"})
_NON_COMPUTE_ANY = frozenset({"ref", "open_questions", "note", "basis", "scope_fr"})


def compute_view(content: Mapping[str, Any]) -> dict[str, Any]:
    def strip(v: Any) -> Any:
        if isinstance(v, dict):
            return {k: strip(x) for k, x in v.items() if k not in _NON_COMPUTE_ANY}
        if isinstance(v, list):
            return [strip(x) for x in v]
        return v

    return {k: strip(v) for k, v in content.items() if k not in _NON_COMPUTE_TOP | _NON_COMPUTE_ANY}


# -- 1. the YAML scan (rule 2) --------------------------------------------------------------------

_INT_DECIMAL = re.compile(r"^-?(0|[1-9][0-9]*)$")
_SEXAGESIMAL = re.compile(r"^[-+]?[0-9][0-9_]*(:[0-5]?[0-9])+$")
_ISO_DATE = re.compile(r"^[0-9]{4}-[0-9]{2}-[0-9]{2}$")
_DATE_LIKE = re.compile(r"^([0-9]{4}-[0-9]{1,2}-[0-9]{1,2}|[0-9]{1,2}[/.][0-9]{1,2}[/.][0-9]{4})$")
_PERCENT_SIGN = re.compile(r"^[-+]?[0-9.,\s]*[0-9][0-9.,\s]*%$")
_TAG = "tag:yaml.org,2002:"
_STR, _MAP, _SEQ, _MERGE = (_TAG + t for t in ("str", "map", "seq", "merge"))
#: The YAML core schema's scalar tags (what SafeLoader resolves a plain scalar to). Any other tag
#: (`!fr`, `!!python/…`, `!!binary`, `!!set`, `!!omap`, `!!value`…) is refused before anything is
#: constructed (rule 2): a pack is plain data.
_CORE_SCALARS = frozenset(_TAG + t for t in ("str", "int", "float", "bool", "null", "timestamp"))
_ANCHOR = (
    "a value is written once, where it applies: no anchor (&), alias (*) or merge key (<<)"
    " (design §7.6 rule 2)"
)


class _Loader(yaml.SafeLoader):
    """SafeLoader that remembers the nodes written with an anchor (`&name`), which the scan refuses
    (an alias `*name` needs one, and a merge key `<<` is refused on its own)."""

    def __init__(self, stream: str) -> None:
        super().__init__(stream)
        self.anchored: dict[int, str] = {}

    def compose_node(self, parent: yaml.Node | None, index: int) -> yaml.Node | None:
        anchor = None
        if not self.check_event(yaml.AliasEvent) and self.check_event(yaml.NodeEvent):
            # the stubs leave peek_event untyped: the parser's next event, here a node's
            event: yaml.NodeEvent = getattr(self, "peek_event")()  # noqa: B009
            anchor = event.anchor
        node = super().compose_node(parent, index)
        if anchor is not None and node is not None:
            self.anchored[id(node)] = str(anchor)
        return node


def _compose(text: str) -> tuple[yaml.Node | None, dict[int, str]]:
    loader = _Loader(text)
    try:
        return loader.get_single_node(), loader.anchored
    finally:
        loader.dispose()


class _Scan:
    """Rule 2 on the YAML nodes, before any value is constructed."""

    def __init__(self, errors: _Errors, anchored: Mapping[int, str]) -> None:
        self.errors = errors
        self.anchored = anchored
        self.seen: set[int] = set()  # anchored nodes met (a later meeting is an alias)

    def node(self, node: yaml.Node, path: Path_) -> None:
        # An anchored node is never descended into, so an alias can form no cycle (`&r [*r]`).
        if id(node) in self.anchored:
            name = self.anchored[id(node)]
            what = f"an alias (*{name})" if id(node) in self.seen else f"an anchor (&{name})"
            self.seen.add(id(node))
            self.errors.add("yaml_anchor", path, f"{what}: {_ANCHOR}")
            return
        if isinstance(node, yaml.ScalarNode):
            if node.tag not in _CORE_SCALARS:
                self._tag(node, path)
            else:
                _scan_scalar(node, path, self.errors)
        elif isinstance(node, yaml.MappingNode):
            if node.tag != _MAP:
                self._tag(node, path)
                return
            self.mapping(node, path)
        elif isinstance(node, yaml.SequenceNode):
            if node.tag != _SEQ:
                self._tag(node, path)
                return
            for i, v in enumerate(node.value):
                self.node(v, (*path, i))

    def _tag(self, node: yaml.Node, path: Path_) -> None:
        tag = node.tag.replace(_TAG, "!!")
        self.errors.add(
            "yaml_tag",
            path,
            f"the tag {tag}: a pack holds plain strings, integers, true/false, ISO dates, mappings"
            " and lists only (the YAML core schema)",
        )

    def mapping(self, node: yaml.MappingNode, path: Path_) -> None:
        seen: set[str] = set()
        for k, v in node.value:
            if isinstance(k, yaml.ScalarNode) and k.tag == _MERGE:
                self.errors.add("yaml_anchor", (*path, k.value), f"a merge key: {_ANCHOR}")
                continue
            if not isinstance(k, yaml.ScalarNode) or k.tag != _STR or id(k) in self.anchored:
                self._key(k, path)
                continue
            key = k.value
            _scan_scalar(k, (*path, key), self.errors)
            if key in seen:
                self.errors.add(
                    "duplicate_key", (*path, key), f"`{key}` appears twice in this mapping"
                )
            seen.add(key)
            float_rate = isinstance(v, yaml.ScalarNode) and v.tag == _TAG + "float"
            quoted = isinstance(v, yaml.ScalarNode) and v.style in ("'", '"')
            if key in RATE_KEYS and not quoted and not float_rate:
                shown = v.value if isinstance(v, yaml.ScalarNode) else "a non-scalar"
                self.errors.add(
                    "unquoted_percent",
                    (*path, key),
                    f'a rate is a quoted string (`{key}: "3"`), not {shown!r}',
                )
                continue
            self.node(v, (*path, key))

    def _key(self, k: yaml.Node, path: Path_) -> None:
        line = k.start_mark.line + 1
        if id(k) in self.anchored:
            what = f"an anchor (&{self.anchored[id(k)]})"
        elif isinstance(k, yaml.ScalarNode):
            what = f"{k.tag.replace(_TAG, '!!')} {k.value!r}"
        else:
            what = "a list" if isinstance(k, yaml.SequenceNode) else "a mapping"
        where = (*path, k.value) if isinstance(k, yaml.ScalarNode) else path
        self.errors.add(
            "mapping_key", where, f"line {line}: a key is a plain string, not {what} (rule 2)"
        )


def _calendar_date(value: str) -> bool:
    try:
        date.fromisoformat(value)
    except ValueError:
        return False
    return True


def _scan_scalar(node: yaml.ScalarNode, path: Path_, errors: _Errors) -> None:
    tag, value = node.tag, node.value
    if tag == _TAG + "float":
        errors.add(
            "float_scalar", path, f"a float ({value!r}): rates are quoted strings, amounts integers"
        )
    elif tag == _TAG + "int" and _SEXAGESIMAL.match(value):
        errors.add("sexagesimal_scalar", path, f"{value!r} reads as a sexagesimal (base 60) number")
    elif tag == _TAG + "int" and not _INT_DECIMAL.match(value):
        errors.add("integer_format", path, f"{value!r}: an integer is written in plain decimal")
    elif tag == _TAG + "bool" and value not in ("true", "false"):
        errors.add("boolean_word", path, f"{value!r}: a boolean is true or false")
    elif tag == _TAG + "timestamp" and not _ISO_DATE.match(value):
        errors.add("non_iso_date", path, f"{value!r}: a date is ISO YYYY-MM-DD, with no time")
    elif tag == _TAG + "timestamp" and not _calendar_date(value):
        errors.add("non_iso_date", path, f"{value!r} is not a calendar date")
    elif tag == _STR and _DATE_LIKE.match(value) and not _ISO_DATE.match(value):
        errors.add("non_iso_date", path, f"{value!r}: a date is ISO YYYY-MM-DD")
    elif tag == _STR and node.style is None and _PERCENT_SIGN.match(value):
        errors.add("unquoted_percent", path, f"{value!r}: a rate is a quoted string, without « % »")


def yaml_scan(text: str, file: str) -> list[PackError]:
    """Rule 2's scan on any YAML document of the engine (a pack, a golden case, a SIGNOFF): no
    float, sexagesimal or non-decimal integer, unquoted rate, YAML 1.1 boolean word, non-ISO date,
    duplicate key, anchor, merge key or foreign tag. Empty: the text may be read."""
    errors = _Errors(file)
    try:
        node, anchored = _compose(text)
    except (yaml.YAMLError, RecursionError) as exc:
        errors.add("yaml_syntax", (), f"not YAML ({exc})")
        return errors.items
    if node is None:
        errors.add("yaml_syntax", (), "empty")
        return errors.items
    _Scan(errors, anchored).node(node, ())
    return errors.items


# -- 2. the semantic rules (rules 3-15) -----------------------------------------------------------


def _walk(value: Any, path: Path_ = ()) -> Iterator[tuple[Path_, Any]]:
    yield path, value
    if isinstance(value, dict):
        for k, v in value.items():
            yield from _walk(v, (*path, k))
    elif isinstance(value, list):
        for i, v in enumerate(value):
            yield from _walk(v, (*path, i))


def _list(value: Any) -> list[Any]:
    return value if isinstance(value, list) else []


def _dict(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _refs(value: Any) -> list[tuple[int | None, Any]]:
    if isinstance(value, list):
        return [(i, v) for i, v in enumerate(value)]
    return [(None, value)]


_PERIOD = re.compile(r"P([1-9][0-9]?)Y")
#: Neither side of a word: a letter, a digit, « _ » or a hyphen (« vingt-deux », « non-paiement »);
#: an apostrophe ends an elided word (« d'un »: « un » is a word).
_NOT_AFTER_A_WORD = r"(?<![\w-])"
_NOT_BEFORE_A_WORD = r"(?![\w-])"


def states_period(period: str, text: str) -> bool:
    """`text` states `period` (`P<n>Y`): its number, in words (PERIOD_WORDS) or digits, then « an »
    or « ans », as whole words, case aside (M3b-1 review round 2, `limitation_basis_period`)."""
    m = _PERIOD.fullmatch(period)
    if m is None:
        return False
    n = int(m.group(1))
    numbers = [str(n), *([PERIOD_WORDS[n]] if n in PERIOD_WORDS else [])]
    pattern = (
        rf"{_NOT_AFTER_A_WORD}(?:{'|'.join(map(re.escape, numbers))})\s+ans?{_NOT_BEFORE_A_WORD}"
    )
    return re.search(pattern, text, re.IGNORECASE) is not None


def whole_word_span(span: str, text: str) -> bool:
    """`span` is `text`'s own words, whole: it occurs in it, case and spacing included, starting
    and ending on a letter or digit, and no word goes on past either end (M3b-1 review round 2,
    `limitation_scope`)."""
    if not span or not (span[0].isalnum() and span[-1].isalnum()):
        return False
    pattern = rf"{_NOT_AFTER_A_WORD}{re.escape(span)}{_NOT_BEFORE_A_WORD}"
    return re.search(pattern, text) is not None


class _Checker:
    def __init__(
        self, doc: dict[str, Any], errors: _Errors, open_questions: frozenset[str]
    ) -> None:
        self.doc = doc
        self.errors = errors
        self.open_questions = open_questions
        self.references = _dict(doc.get("legal_references"))
        pack = doc.get("pack")
        claim, _, regime = pack.partition(".") if isinstance(pack, str) else ("", "", "")
        self.claim_type = claim
        self.regime = regime if regime in LEGAL_REGIMES else None

    def add(self, code: str, path: Path_, reason: str) -> None:
        self.errors.add(code, path, reason)

    def run(self) -> None:
        self.pack_code()
        self.status_keys()
        self.recovery_fee()
        self.applies_by()
        self.ccd2_cut_off()
        self.references_()
        self.open_questions_()
        self.components()
        self.streams()
        self._late_fallback()
        self.charges()
        self.capitalisation()
        self.allocation()
        self.limitation()
        self.conventions()
        self.indices()
        self.rule_ids()
        self.hors_calcul()

    # rule 0
    def pack_code(self) -> None:
        pack = self.doc.get("pack")
        if not isinstance(pack, str) or "." not in pack:
            return  # the schema names it
        if self.claim_type not in CLAIM_TYPES or self.regime is None:
            self.add(
                "pack_code",
                ("pack",),
                f"{pack!r} is not <claim_type>.<legal_regime> of a known claim type and regime"
                f" (claim types: {sorted(CLAIM_TYPES)}; regimes: {list(LEGAL_REGIMES)})",
            )

    def rule_ids(self) -> None:
        seen: set[str] = set()
        for section in ("streams", "charges"):
            for i, rule in enumerate(_list(self.doc.get(section))):
                rid = _dict(rule).get("id")
                if isinstance(rid, str):
                    if rid in seen:
                        self.add(
                            "duplicate_rule_id", (section, i, "id"), f"the id {rid!r} is used twice"
                        )
                    seen.add(rid)

    # rule 15
    def status_keys(self) -> None:
        for path, value in _walk(self.doc):
            if isinstance(value, dict):
                for k in value:
                    if k in STATUS_KEYS:
                        self.add(
                            "status_in_yaml",
                            (*path, k),
                            f"`{k}` is never in the YAML: a version is VALIDATED only by a row of"
                            " public.rule_pack_validation (design §7.6 rule 15)",
                        )

    # rule 6: no recovery fee, anywhere
    def recovery_fee(self) -> None:
        for path, value in _walk(self.doc):
            if isinstance(value, dict) and "recovery_fee" in value:
                self.add("recovery_fee", (*path, "recovery_fee"), _RECOVERY_FEE)
            elif value == "recovery_fee":
                self.add("recovery_fee", path, _RECOVERY_FEE)

    # rule 14
    def applies_by(self) -> None:
        if "applies_by" not in self.doc:
            self.add(
                "applies_by_missing",
                ("applies_by",),
                "a pack declares applies_by (accrual_day, contract_date or invoice_issue_date):"
                " law time",
            )
        if "transitional_ref" not in self.doc:
            self.add(
                "applies_by_missing",
                ("transitional_ref",),
                "a pack cites the transitional reference of its applies_by (`transitional_ref`)",
            )

    # rule 14 (M3b-4): the regime's contract-date cut
    def ccd2_cut_off(self) -> None:
        """Ord. 2025-880 art. 99: the pre-CCD2 pack covers contracts concluded before 2026-11-20
        (« Les contrats de crédit en cours au 20 novembre 2026 restent régis par les dispositions
        […] dans leur rédaction antérieure […] »), the CCD2 pack those from that day (« I. - La
        présente ordonnance entre en vigueur le 20 novembre 2026. »)."""
        coverage = _dict(self.doc.get("coverage"))
        if (
            self.regime == "consumer_credit_pre_ccd2"
            and coverage.get("contract_date_before") != CCD2_FROM
        ):
            self.add(
                "ccd2_cut_off",
                ("coverage", "contract_date_before"),
                "« Les contrats de crédit en cours au 20 novembre 2026 restent régis par les"
                " dispositions […] dans leur rédaction antérieure […] » (ord. 2025-880 art. 99"
                " II): the pre-CCD2 pack covers contracts before it, `contract_date_before:"
                f" {CCD2_FROM}`, not {coverage.get('contract_date_before')!r}",
            )
        start = coverage.get("contract_date_from")
        if self.regime == "consumer_credit_pre_ccd2" and not (
            isinstance(start, str) and _ISO_DATE.match(start) and start >= CONTRACT_LAW_FROM
        ):
            self.add(
                "ccd2_cut_off",
                ("coverage", "contract_date_from"),
                "« Les contrats conclus avant cette date demeurent soumis à la loi ancienne, y"
                " compris pour leurs effets légaux et pour les dispositions d'ordre public. » (ord."
                " 2016-131 art. 9; review round 1, LAW-7): the pre-CCD2 pack covers contracts from"
                f" `contract_date_from: {CONTRACT_LAW_FROM}` or later, not {start!r}",
            )
        if self.regime == "consumer_credit_ccd2" and not (
            isinstance(start, str) and _ISO_DATE.match(start) and start >= CCD2_FROM
        ):
            self.add(
                "ccd2_cut_off",
                ("coverage", "contract_date_from"),
                "« I. - La présente ordonnance entre en vigueur le 20 novembre 2026. » (ord."
                " 2025-880 art. 99): the CCD2 pack covers contracts from it, `contract_date_from:"
                f" {CCD2_FROM}` or later, not {start!r}",
            )

    # rule 3
    def references_(self) -> None:
        for key, ref in self.references.items():
            entry = _dict(ref)
            lacking = [f for f in ("url", "read_on", "quote") if not entry.get(f)]
            if lacking:
                self.add(
                    "reference_incomplete",
                    ("legal_references", key),
                    f"a reference carries its URL, read date and verbatim quote; {key} lacks"
                    f" {', '.join(lacking)}",
                )
            if isinstance(ref, dict) and not entry.get("versions_read"):
                self.add(
                    "versions_read_missing",
                    ("legal_references", key),
                    f"{key} names no versions read (`versions_read`: the versions of the text the"
                    " pack"
                    " encodes, each read; a decision's one version is its date): design §7.1",
                )
        if "transitional_ref" in self.doc:
            self._resolve(self.doc["transitional_ref"], ("transitional_ref",))
        for path, value in _walk(self.doc):
            if isinstance(value, dict) and "ref" in value and path[:1] != ("legal_references",):
                self._resolve(value["ref"], (*path, "ref"))

    def _resolve(self, value: Any, path: Path_) -> None:
        for i, key in _refs(value):
            if isinstance(key, str) and key not in self.references:
                where = path if i is None else (*path, i)
                self.add("reference_unresolved", where, f"{key!r} is not a key of legal_references")

    def _require_ref(self, rule: Any, path: Path_) -> None:
        if isinstance(rule, dict) and "ref" not in rule:
            self.add("reference_missing", path, _REF_REQUIRED)

    def open_questions_(self) -> None:
        for path, value in _walk(self.doc):
            if isinstance(value, dict) and isinstance(value.get("open_questions"), list):
                for i, oq in enumerate(value["open_questions"]):
                    if isinstance(oq, str) and oq not in self.open_questions:
                        self.add(
                            "open_question_unknown",
                            (*path, "open_questions", i),
                            f"{oq} is not an open question of docs/COMPLIANCE.md §9",
                        )

    # rule 6, rule 7
    def components(self) -> None:
        declared = _dict(self.doc.get("components"))
        whitelist = self.doc.get("whitelist")
        pack_whitelist = set(whitelist) if isinstance(whitelist, list) else None
        for code, spec in declared.items():
            path: Path_ = ("components", code)
            entry = _dict(spec)
            self._require_ref(spec, path)
            if code == "recovery_fee":
                continue  # named above
            family = COMPONENTS.get(code)
            if family is None:
                self.add(
                    "component_unknown", path, f"{code!r} is not a component of the vocabulary"
                )
                continue
            if code in OPENING_COMPONENTS:
                self.add(
                    "component_not_allowed",
                    path,
                    f"{code} is the seller's opening, never posted by the engine",
                )
                continue
            if entry.get("family") is not None and entry.get("family") != family:
                self.add(
                    "component_family",
                    (*path, "family"),
                    f"{code} is of the family {family}, not {entry.get('family')}",
                )
            if family == "cost" and entry.get("requires") != "enforceable_title":
                self.add(
                    "cost_without_title",
                    path,
                    f"{code} is a cost: it needs `requires: enforceable_title`"
                    " (CPCE L111-8, CPCE-09)",
                )
            if (
                code == "b2b_flat_indemnity"
                and self.regime is not None
                and self.regime != "commercial_b2b"
            ):
                self.add(
                    "flat_indemnity_regime",
                    path,
                    f"the €40 (L441-10 II, D441-5) is for commercial_b2b only, not {self.regime}",
                )
                continue
            if self.regime is not None and code not in REGIME_WHITELIST[self.regime]:
                self.add(
                    "component_not_allowed",
                    path,
                    f"{code} is not in the whitelist of {self.regime}"
                    f" ({sorted(REGIME_WHITELIST[self.regime])}; design §5.3, INT-05)",
                )
            elif pack_whitelist is not None and code not in pack_whitelist:
                self.add("component_not_allowed", path, f"{code} is not in the pack's whitelist")
        if pack_whitelist is not None and self.regime is not None:
            for i, code in enumerate(_list(whitelist)):
                allowed = REGIME_WHITELIST[self.regime] | {"principal"}
                if isinstance(code, str) and code not in allowed and code != "recovery_fee":
                    self.add(
                        "component_not_allowed",
                        ("whitelist", i),
                        f"{code} is not in the whitelist of {self.regime} (design §5.3, INT-05)",
                    )

    def _posted(self, code: Any, path: Path_, rule: str) -> None:
        """A stream posts an interest-family component, a charge an indemnity (design §5.3:
        `accrual`, `charge`); either posts only a component the pack declares, so the regime's
        whitelist applies to every component the engine posts. No pack rule posts a cost: a cost
        is posted only from an act with its evidence (M3a-3, LG009), never from a pack amount."""
        if not isinstance(code, str) or code not in COMPONENTS:
            return  # unknown or recovery_fee: named elsewhere
        family = COMPONENTS[code]
        if rule == "charge" and family == "cost":
            self.add("cost_charge", path, f"{code} is a cost: {_COST_CHARGE}")
            return
        want = "interest" if rule == "stream" else "indemnity"
        if family != want:
            self.add(
                "component_family",
                path,
                f"a {rule} posts an {want}-family component; {code} is of the family {family}",
            )
        elif code not in _dict(self.doc.get("components")):
            self.add(
                "component_not_allowed",
                path,
                f"{code}: a {rule} posts only a component the pack declares under `components`"
                " (whose whitelist then applies)",
            )

    def _component_ref(self, code: Any, path: Path_) -> str | None:
        """A component named by a rule: it exists (else component_unknown); its family."""
        if not isinstance(code, str) or code == "recovery_fee":
            return None
        family = COMPONENTS.get(code)
        if family is None:
            self.add("component_unknown", path, f"{code!r} is not a component of the vocabulary")
        return family

    # rule 4, rule 9, rule 3 (streams)
    def streams(self) -> None:
        accrued: dict[str, int] = {}
        no_interest = {
            c.get("component")
            for c in map(_dict, _list(self.doc.get("charges")))
            if c.get("bears_interest") is False
        }
        for i, stream in enumerate(_list(self.doc.get("streams"))):
            path: Path_ = ("streams", i)
            s = _dict(stream)
            self._require_ref(stream, path)
            self._require_ref(s.get("start"), (*path, "start"))
            for j, until in enumerate(_list(s.get("until"))):
                self._require_ref(until, (*path, "until", j))
            self._opening_stop(s, path)
            self._admissibility_stop(s, path)
            self._consumer_notice_start(s, path)
            self._b2c_rate(s, path)
            self._acceleration_notice(s, path)
            self._opening_keep(s, path)
            self._b2b_rates(s, path)
            self._component_ref(s.get("component"), (*path, "component"))
            self._posted(s.get("component"), (*path, "component"), "stream")
            self._once(s.get("component"), accrued, i, (*path, "component"), "stream")
            for j, code in enumerate(_list(s.get("base"))):
                family = self._component_ref(code, (*path, "base", j))
                if code in no_interest:
                    self.add(
                        "base_bears_no_interest",
                        (*path, "base", j),
                        f"{code} is posted by a charge with `bears_interest: false`: no stream"
                        " bears"
                        " interest on it",
                    )
                if family == "interest" and code != "capitalised_interest":
                    self.add(
                        "interest_on_interest",
                        (*path, "base", j),
                        f"{code} is interest: a stream's base holds no interest but"
                        " capitalised_interest"
                        " (C. civ. 1343-2; design §7.6 rule 4)",
                    )
            for j, stop in enumerate(_list(s.get("stop"))):
                self._require_ref(stop, (*path, "stop", j))
            for j, step in enumerate(_list(s.get("steps"))):
                self._require_ref(step, (*path, "steps", j))
                if not _is_legal_rate(s.get("rate")):
                    self.add(
                        "l313_3_scope",
                        (*path, "steps", j),
                        "the L313-3 step (+5 points) applies to a legal-rate stream only: this"
                        " stream's rate is not the legal-rate index (design §7.6 rule 9)",
                    )

    def _opening_stop(self, s: dict[str, Any], path: Path_) -> None:
        """Every computed interest stream of a professional debtor's pack stops at an opening
        judgment (C. com. L622-28; L641-3; M3b-1, LR-5). The engine applies the stop anyway
        (rules.UNIVERSAL_STOPS); the pack states it, with its text, so the pack says what it
        computes."""
        if self.regime not in OPENING_STOP_REGIMES or "rate" not in s:
            return
        if not any(
            _dict(x).get("event") == "collective_proceeding_opened" for x in _list(s.get("stop"))
        ):
            self.add(
                "opening_stop_missing",
                (*path, "stop"),
                "an interest stream of a professional debtor stops at the opening judgment: « Le"
                " jugement"
                " d'ouverture arrête le cours des intérêts légaux et conventionnels, ainsi que de"
                " tous intérêts"
                " de retard et majorations […] » (C. com. L622-28): `stop: [{event:"
                " collective_proceeding_opened, ref: …}]`",
            )

    def _cites(self, ref: Any, text: str) -> bool:
        """Whether `ref` cites the text at `…/<text>`: a reference whose URL ends with its path,
        never one that merely contains it (C. postes et comm. électr. L34-2-1's URL holds
        L34-2's path)."""
        return any(
            str(_dict(self.references.get(key)).get("url", "")).rstrip("/").endswith(f"/{text}")
            for _, key in _refs(ref)
            if isinstance(key, str)
        )

    def _admissibility_stop(self, s: dict[str, Any], path: Path_) -> None:
        """Every stream of a consumer debtor's pack ends at a surendettement admissibility, by
        `stop` or `until`, citing its text (M3b-2; review round 1, LAW-7): « Les créances
        figurant dans l'état d'endettement du débiteur dressé par la commission ne peuvent
        produire d'intérêts ou générer de pénalités de retard à compter de la date de
        recevabilité […] » (C. conso L722-14). The engine applies the stop anyway
        (rules.UNIVERSAL_STOPS); the pack states it with its text."""
        if self.regime not in CONSUMER_DEBTORS:
            return
        ends = [
            (key, j, _dict(x))
            for key in ("stop", "until")
            for j, x in enumerate(_list(s.get(key)))
            if _dict(x).get("event") == "surendettement_admissible"
        ]
        if not ends:
            self.add(
                "admissibility_stop_missing",
                (*path, "stop"),
                "a consumer debtor's claims « […] ne peuvent produire d'intérêts ou générer de"
                " pénalités de retard à compter de la date de recevabilité […] » (C. conso"
                " L722-14): `stop: [{event: surendettement_admissible, ref: …}]` (or the same in"
                " `until`)",
            )
            return
        cited = [(key, j, x) for key, j, x in ends if x.get("ref") is not None]
        # a stop without any `ref` is `reference_missing`'s (rule 3); one citing another text: ours
        if cited and not any(self._cites(x.get("ref"), L722_14_TEXT) for _, _, x in cited):
            key, j, first = cited[0]
            self.add(
                "admissibility_stop_missing",
                (*path, key, j, "ref"),
                "the stop at a surendettement admissibility is C. conso L722-14's (« Les créances"
                " figurant dans l'état d'endettement du débiteur dressé par la commission ne"
                " peuvent produire d'intérêts ou générer de pénalités de retard à compter de la"
                " date de recevabilité […] »): cite it, a reference whose URL ends with"
                f" …/{L722_14_TEXT}, not {first.get('ref')!r}",
            )

    def _consumer_notice_start(self, s: dict[str, Any], path: Path_) -> None:
        """A consumer's legal interest runs « […] à compter de la mise en demeure. » (C. civ.
        1231-6): from its receipt, the notice recorded with its document (M3b-2). Never from the
        due date — C. civ. 1344's « […] si le contrat le prévoit, par la seule exigibilité de
        l'obligation. » is not used for a consumer (OQ-3) —, never from the day it was sent, never
        from the seller's tape."""
        if self.regime != "consumer_b2c" or "rate" not in s:
            return
        start = _dict(s.get("start"))
        where: Path_ = (*path, "start")
        if start.get("event") != "formal_notice":
            self.add(
                "consumer_notice_start",
                where,
                "a consumer's legal interest runs « […] à compter de la mise en demeure. » (C. civ."
                " 1231-6); the contract's exigibility as the notice (C. civ. 1344) is not used"
                " for a consumer (OQ-3): `start: {event: formal_notice, date: received_on,"
                " requires_evidence: true, ref: …}`",
            )
        elif start.get("date") != "received_on":
            self.add(
                "consumer_notice_start",
                (*where, "date"),
                "a notice puts the debtor on notice once received: `date: received_on`, not"
                f" {start.get('date')!r}",
            )
        elif start.get("requires_evidence") is not True:
            self.add(
                "consumer_notice_start",
                (*where, "requires_evidence"),
                "a notice counts only recorded with its document, never from the seller's tape:"
                " `requires_evidence: true`",
            )

    def _b2c_rate(self, s: dict[str, Any], path: Path_) -> None:
        """A consumer's interest stream bears « l'intérêt au taux légal » (C. civ. 1231-6), the
        rate of the creditor's category at each day, per semester (CMF L313-2 al. 2 and 3; M3b-2
        review round 1, LAW-1): `B2C_LEGAL_RATE`, nothing else."""
        if self.regime != "consumer_b2c" or "rate" not in s:
            return
        if s.get("rate") != dict(B2C_LEGAL_RATE):
            self.add(
                "statutory_constant",
                (*path, "rate"),
                "a consumer's late payment gives « l'intérêt au taux légal » (C. civ. 1231-6),"
                " and « Il comprend un taux applicable lorsque le créancier est une personne"
                " physique n'agissant pas pour des besoins professionnels et un taux applicable"
                " dans tous les autres cas. » (CMF L313-2 al. 2), « Il est calculé"
                " semestriellement […] » (al. 3): the creditor's category at each day,"
                f" `rate: {dict(B2C_LEGAL_RATE)}`, not {s.get('rate')!r}",
            )

    def _acceleration_notice(self, s: dict[str, Any], path: Path_) -> None:
        """A loan pack's acceleration counts only after a notice that states the debtor's delay,
        expired before it (M3b-3, brief B2): « […] sans la délivrance d'une mise en demeure restée
        sans effet, précisant le délai dont dispose le débiteur pour y faire obstacle […] » (Cass.
        1re civ. 3 juin 2015, 14-15.655), required of every professional loan too (OQ-101,
        conservative)."""
        start = _dict(s.get("start"))
        if self.regime not in LOAN_REGIMES or start.get("event") != "acceleration":
            return
        if _dict(start.get("requires")) != ACCELERATION_REQUIRES:
            self.add(
                "acceleration_notice_required",
                (*path, "start"),
                "an acceleration counts only after « […] une mise en demeure restée sans effet,"
                " précisant le délai dont dispose le débiteur pour y faire obstacle […] » (Cass."
                f" 1re civ. 3 juin 2015; OQ-101): `requires: {ACCELERATION_REQUIRES}`",
            )

    def _opening_keep(self, s: dict[str, Any], path: Path_) -> None:
        """L622-28's loan exception as the pack builds it (M3b-3): « […] à moins qu'il ne s'agisse
        des intérêts résultant de contrats de prêt conclus pour une durée égale ou supérieure à un
        an ou de contrats assortis d'un paiement différé d'un an ou plus. » (C. com. L622-28 al. 1)
        — a loan of a year or more, the contract's rate on the capital. Two conservative defaults,
        never the text's rule (review round 1, LAW-1, LAW-2; OQ-58): sauvegarde and redressement
        only, a liquidation being hors calcul (L641-3 applies the first sentence to it, its loan
        exception included: Cass. com. 9 sept. 2026, 25-16.955), and the late margin not computed
        (the exception covers the contract's late interest too: Cass. com. 16 juin 2021,
        20-13.989)."""
        for j, stop in enumerate(_list(s.get("stop"))):
            st = _dict(stop)
            if "keep_if" not in st:
                continue
            where: Path_ = (*path, "stop", j)
            keep = _dict(st.get("keep_if"))
            kinds = _list(keep.get("kinds"))
            if not kinds or not set(kinds) <= OPENING_KEEP_KINDS:
                self.add(
                    "opening_keep_scope",
                    (*where, "keep_if", "kinds"),
                    "the contract rate is kept in sauvegarde and redressement only, a liquidation"
                    " being hors calcul: the conservative default (OQ-58), not the text's rule —"
                    " L641-3 applies « […] la première phrase de l'article L. 622-28 […] » to a"
                    " liquidation, its loan exception included (Cass. com. 9 sept. 2026,"
                    " 25-16.955 ¶5: « Seuls les intérêts résultant d'un contrat de prêt conclu"
                    " pour une durée égale ou supérieure à un an […] échappent à la règle de"
                    " l'arrêt du cours des intérêts […] rendue applicable au redressement et à la"
                    f" liquidation judiciaires […] »); not {kinds!r}",
                )
            if keep.get("loan_term_ge") != OPENING_KEEP_TERM:
                self.add(
                    "opening_keep_scope",
                    (*where, "keep_if", "loan_term_ge"),
                    "« […] contrats de prêt conclus pour une durée égale ou supérieure à un an"
                    f" […] » (C. com. L622-28): `loan_term_ge: {OPENING_KEEP_TERM}`, not"
                    f" {keep.get('loan_term_ge')!r}",
                )
            if _dict(st.get("keep_rate")) != OPENING_KEEP_RATE:
                self.add(
                    "opening_keep_scope",
                    (*where, "keep_rate"),
                    "the late margin is not computed after an opening: the conservative default"
                    " (OQ-58), not the text's rule — « […] l'exception à la règle de l'arrêt du"
                    " cours des intérêts […] vise, aux termes même de ce texte, tous intérêts,"
                    " sans en exclure les intérêts de retard prévus par ces conventions. » (Cass."
                    f" com. 16 juin 2021, 20-13.989 ¶5): `keep_rate: {OPENING_KEEP_RATE}`",
                )

    def _late_fallback(self) -> None:
        """A loan pack's fallback for a contract without a late clause — legal interest from the
        notice, « Les dommages et intérêts dus à raison du retard dans le paiement d'une obligation
        de somme d'argent consistent dans l'intérêt au taux légal, à compter de la mise en demeure.
        » (C. civ. 1231-6) — runs only without that clause: `enabled_if_absent` exactly the late
        stream's `requires_one_of`, never beside the contract's late interest (review round 1,
        VAL-1)."""
        if self.regime not in LOAN_REGIMES:
            return
        streams = [_dict(x) for x in _list(self.doc.get("streams"))]
        late = [sorted(map(str, _list(s.get("requires_one_of")))) for s in streams]
        needed = next((x for x in late if x), None)
        if needed is None:
            return
        for i, s in enumerate(streams):
            start = _dict(s.get("start"))
            if s.get("requires_one_of") or "source" in s or start.get("event") == "acceleration":
                continue
            if sorted(map(str, _list(s.get("enabled_if_absent")))) != needed:
                self.add(
                    "late_fallback_condition",
                    ("streams", i),
                    "« Les dommages et intérêts dus à raison du retard dans le paiement d'une"
                    " obligation de somme d'argent consistent dans l'intérêt au taux légal, à"
                    " compter de la mise en demeure. » (C. civ. 1231-6): the fallback for a"
                    " contract without a late clause, never beside its late interest —"
                    f" `enabled_if_absent: {needed}`",
                )

    # rule 3 (hors calcul): each cause cites its text (M3b-1, LR-6)
    def hors_calcul(self) -> None:
        causes = _list(self.doc.get("hors_calcul_if"))
        for i, cause in enumerate(causes):
            self._require_ref(cause, ("hors_calcul_if", i))
        if self.regime in CONSUMER_INSTALMENT_REGIMES:
            self._consumer_hors_calcul(causes)
        if self.regime == "professional_credit" and not any(
            _dict(c).get("event") == "collective_proceeding_opened"
            and _dict(c).get("kind") == "liquidation"
            for c in causes
        ):
            self.add(
                "liquidation_hors_calcul",
                ("hors_calcul_if",),
                "a liquidation is hors calcul from its date: the conservative default (OQ-58:"
                " L643-1 makes the claims due; whether the contract's interest keeps running is for"
                " counsel), not the text's rule — L641-3 applies « […] la première phrase de"
                " l'article L. 622-28 […] » to it, its loan exception included (Cass. com. 9 sept."
                " 2026, 25-16.955): `{event: collective_proceeding_opened, kind: liquidation, ref:"
                " <its text>}`",
            )

    def _consumer_hors_calcul(self, causes: list[Any]) -> None:
        """M3b-4 review round 1 (LAW-7): what the consumer instalment loan's engine cannot compute
        stays hors calcul — surendettement measures (C. conso L733-1 2° « Imputer les paiements,
        d'abord sur le capital ; ») and a variable rate (the schedule's interest is the fixed
        rate's). The measures whatever their kind or flags (review round 2): a cause that reads
        only some (`kind`, `any`) would compute the others."""
        if not any(
            _dict(c).get("event") == "surendettement_measures"
            and not {"kind", "any"} & set(_dict(c))
            for c in causes
        ):
            self.add(
                "consumer_hors_calcul",
                ("hors_calcul_if",),
                "« Imputer les paiements, d'abord sur le capital ; » (C. conso L733-1 2°): the"
                " measures are hors calcul whatever their kind or flags,"
                " `{event: surendettement_measures, ref: …}`",
            )
        if not any(_dict(_dict(c).get("terms")).get("rate_type") == "variable" for c in causes):
            self.add(
                "consumer_hors_calcul",
                ("hors_calcul_if",),
                "a variable rate is hors calcul: `{terms: {rate_type: variable}, ref: …}`",
            )
        rate_type = _dict(_dict(self.doc.get("inputs")).get("contract_terms.rate_type"))
        if "variable" in _list(rate_type.get("allowed")):
            self.add(
                "consumer_hors_calcul",
                ("inputs", "contract_terms.rate_type", "allowed"),
                "a variable rate is hors calcul: never an allowed `rate_type`",
            )

    # rule 10, rule 7, rule 3 (charges)
    def charges(self) -> None:
        posted: dict[str, int] = {}
        for i, charge in enumerate(_list(self.doc.get("charges"))):
            path: Path_ = ("charges", i)
            c = _dict(charge)
            self._require_ref(charge, path)
            component = c.get("component")
            self._component_ref(component, (*path, "component"))
            self._posted(component, (*path, "component"), "charge")
            self._once(component, posted, i, (*path, "component"), "charge")
            # a component the pack does not declare is refused as such (component_not_allowed, in
            # _posted); its own frequency and clause are read once it is declared
            declared = component in _dict(self.doc.get("components"))
            base = _dict(c.get("percent_of")).get("base")
            for j, code in enumerate(_list(base)):
                self._component_ref(code, (*path, "percent_of", "base", j))
            for j, cond in enumerate(_list(c.get("unless"))):
                if "event" in _dict(cond):  # a legal bar (L441-10 II, L722-14): it cites its text
                    self._require_ref(cond, (*path, "unless", j))
                included = _dict(cond).get("seller_included")
                if included is not None:
                    self._component_ref(included, (*path, "unless", j, "seller_included"))
                    if (
                        declared
                        and isinstance(component, str)
                        and COMPONENTS.get(component) == "indemnity"
                        and included in COMPONENTS
                        and included != component
                    ):
                        self.add(
                            "seller_skip",
                            (*path, "unless", j, "seller_included"),
                            f"a charge is skipped when the seller already included its own"
                            f" indemnity, {component}, never another one ({included!r}): it would"
                            " be charged twice, or skipped for nothing (M3b-4)",
                        )
            if (
                component == "statutory_indemnity"
                and declared
                and posted.get(component) == i
                and not any("seller_included" in _dict(u) for u in _list(c.get("unless")))
            ):
                self.add(
                    "seller_skip",
                    (*path, "unless"),
                    "the D312-16 indemnity the seller already included is never charged twice:"
                    " `unless: [{seller_included: statutory_indemnity}]` (design §7.5)",
                )
            if component in NOTICE_INDEMNITIES and "formal_notice" not in _list(
                c.get("requires_event")
            ):
                self.add(
                    "indemnity_without_notice",
                    path,
                    f"{component} is owed only once the debtor is put on notice: the charge needs"
                    " `requires_event: [formal_notice]` (C. civ. 1231-5 al. 5;"
                    " design §7.6 rule 10)",
                )
            if component == "b2b_flat_indemnity":
                self._flat_indemnity(c, path, declared=declared)
            if component == "statutory_indemnity":
                self._d312_16(c, path, declared=declared)
            if component == "contractual_indemnity" and declared:
                self._contractual_indemnity(c, path)

    def _once(self, code: Any, seen: dict[str, int], i: int, path: Path_, rule: str) -> None:
        """One rule per component: a stream accrues its component once for each day, a charge posts
        its indemnity once as its text states (review round 2)."""
        if not isinstance(code, str):
            return
        if code not in seen:
            seen[code] = i
            return
        first = f"{rule}s[{seen[code]}]"
        if rule == "stream":
            self.add(
                "stream_multiplicity",
                path,
                f"{code} is accrued by {first} already: one stream per interest component, or it"
                " accrues twice for the same days (design §7.2-§7.5)",
            )
        else:
            self.add(
                "indemnity_multiplicity",
                path,
                f"{code} is posted by {first} already:"
                f" {_ONCE.get(code, 'one charge per component')}",
            )

    def _flat_indemnity(self, c: dict[str, Any], path: Path_, *, declared: bool) -> None:
        """The €40 as D441-5 fixes it, for commercial_b2b only, in EUR (design §7.6 rule 7)."""
        amount = _dict(c.get("amount"))
        if self.regime is not None and self.regime != "commercial_b2b":
            self.add(
                "flat_indemnity_regime",
                path,
                f"the €40 (L441-10 II, D441-5) is for commercial_b2b only, not {self.regime}",
            )
        if amount.get("currency") != "EUR" or "fixed_minor" not in amount:
            where = (*path, "amount", "currency") if "currency" in amount else (*path, "amount")
            self.add(
                "flat_indemnity_currency",
                where,
                "the €40 (D441-5 « fixé à 40 euros ») is a fixed amount in EUR",
            )
        if "fixed_minor" in amount and amount["fixed_minor"] != FLAT_INDEMNITY_MINOR:
            self.add(
                "flat_indemnity_amount",
                (*path, "amount", "fixed_minor"),
                f"D441-5 « […] est fixé à 40 euros. »: fixed_minor is {FLAT_INDEMNITY_MINOR}"
                f" (minor units), not {amount['fixed_minor']!r}; another figure needs"
                " its text and an engine change",
            )
        if declared:
            self._flat_indemnity_frequency(c, path)
            self._flat_indemnity_bars(c, path)

    def _flat_indemnity_bars(self, charge: dict[str, Any], path: Path_) -> None:
        """The €40's legal bars, required (M3b-1, new:charge-bars-not-required), and its day
        (statutory constants)."""
        unless = [_dict(x) for x in _list(charge.get("unless"))]
        if not any(
            u.get("event") == "collective_proceeding_opened"
            and u.get("on_or_before") == "item.due_date"
            for u in unless
        ):
            self.add(
                "flat_indemnity_opening_bar",
                (*path, "unless"),
                "« Toutefois, le créancier ne peut invoquer le bénéfice de ces indemnités lorsque"
                " l'ouverture"
                " d'une procédure de sauvegarde, de redressement ou de liquidation judiciaire"
                " interdit le"
                " paiement à son échéance de la créance qui lui est due. » (C. com. L441-10 II):"
                " `unless:"
                " [{event: collective_proceeding_opened, on_or_before: item.due_date, ref: …}]`",
            )
        if not any(u.get("seller_included") == "b2b_flat_indemnity" for u in unless):
            self.add(
                "flat_indemnity_seller_included",
                (*path, "unless"),
                "the €40 the seller already invoiced is not charged twice (one per late item, CJUE"
                " C-370/21"
                " pt 26; OQ-56): `unless: [{seller_included: b2b_flat_indemnity}]`",
            )
        if not any(_dict(h).get("hold") == "dispute" for h in _list(charge.get("hold_while"))):
            self.add(
                "flat_indemnity_dispute_hold",
                (*path, "hold_while"),
                "the €40 is owed « […] à moins que le débiteur ne soit pas responsable de ces"
                " retards"
                " » (CJUE"
                " C-370/21 pt 26; OQ-56 default: held while disputed): `hold_while:"
                " [{hold: dispute}]`",
            )
        if self.regime == "commercial_b2b" and charge.get("bears_interest") is not False:
            self.add(
                "statutory_constant",
                (*path, "bears_interest"),
                "the €40 is a fixed sum (D441-5 « […] est fixé à 40 euros. »), not a sum due on the"
                " invoice on which L441-10 II's penalties run « […] le jour suivant la date de"
                " règlement figurant sur la facture […] »: `bears_interest: false`",
            )
        at = _dict(charge.get("at"))
        if (
            self.regime == "commercial_b2b"
            and at.get("anchor") == "item.due_date"
            and at.get("offset_days") != B2B_FLAT_INDEMNITY_OFFSET_DAYS
        ):
            self.add(
                "statutory_constant",
                (*path, "at", "offset_days"),
                "the €40 is « […] due au créancier dans le cas où les sommes dues sont réglées"
                " après"
                " cette date"
                " » (C. com. L441-10 II): the day after the due date, `offset_days:"
                f" {B2B_FLAT_INDEMNITY_OFFSET_DAYS}`,"
                f" not {at.get('offset_days')!r}",
            )

    def _b2b_rates(self, stream: dict[str, Any], path: Path_) -> None:
        """The B2B penalties' statutory rates as L441-10 II states them (LM-3): the no-clause rate,
        every floor check and the « unknown » clause (the lower of both, OQ-54)."""
        if self.regime != "commercial_b2b":
            return
        rate = _dict(stream.get("rate"))
        cases = _dict(rate.get("cases"))
        where = (*path, "rate", "cases")
        if "no_clause" in cases and _dict(cases["no_clause"]) != B2B_NO_CLAUSE_RATE:
            self.add(
                "statutory_constant",
                (*where, "no_clause"),
                "without a clause the rate « […] est égal au taux d'intérêt appliqué par la Banque"
                " centrale européenne à son opération de refinancement la plus récente majoré de 10"
                " points de pourcentage » (C. com. L441-10 II), fixed on 1 January and 1 July:"
                f" `{B2B_NO_CLAUSE_RATE}`, not {cases['no_clause']!r}",
            )
        for name, case in cases.items():
            floor = _dict(case).get("floor_check")
            if floor is not None and _dict(floor) != B2B_FLOOR_RATE:
                self.add(
                    "statutory_constant",
                    (*where, name, "floor_check"),
                    "a clause « […] ne peut toutefois fixer un taux inférieur à trois fois le taux"
                    " d'intérêt légal […] » (C. com. L441-10 II): the floor is"
                    f" `{B2B_FLOOR_RATE}`, not {floor!r}",
                )
        if "unknown" in cases:
            lowest = [_dict(x) for x in _list(_dict(cases["unknown"]).get("lowest_of"))]
            expected = [B2B_FLOOR_RATE, B2B_NO_CLAUSE_RATE]
            if len(lowest) != 2 or not all(x in lowest for x in expected):
                self.add(
                    "statutory_constant",
                    (*where, "unknown"),
                    "a clause not known is the lower of « trois fois le taux d'intérêt légal » and"
                    " the ECB rate « […] majoré de 10 points de pourcentage » (C. com. L441-10 II;"
                    " OQ-54's conservative default, design §2.2 #5): `lowest_of:"
                    f" [{B2B_FLOOR_RATE}, {B2B_NO_CLAUSE_RATE}]`",
                )

    def _flat_indemnity_frequency(self, charge: dict[str, Any], path: Path_) -> None:
        """The €40 once per late claim item, from the item's due date (design §3.1, §7.2; OQ-56)."""
        if charge.get("per") != "claim_item":
            self.add(
                "indemnity_frequency",
                (*path, "per"),
                f"{_ONCE['b2b_flat_indemnity']}: `per: claim_item`, not {charge.get('per')!r}",
            )
        if charge.get("when") != "item_paid_or_open_after_due_date":
            self.add(
                "indemnity_frequency",
                (*path, "when"),
                "the €40 is owed for an item « non effectué à l'échéance » (CJUE C-370/21 pt 26):"
                " `when: item_paid_or_open_after_due_date`, not"
                f" {charge.get('when')!r}",
            )
        if _dict(charge.get("at")).get("anchor") != "item.due_date":
            self.add(
                "indemnity_frequency",
                (*path, "at"),
                "the €40 is dated from the late item's own due date"
                f" (`at: {{anchor: item.due_date, …}}`), not {charge.get('at')!r}",
            )

    def _contractual_indemnity(self, charge: dict[str, Any], path: Path_) -> None:
        """The contract's indemnity: only by its clause, in evidence, and the sum it stipulates
        (C. civ. 1231-5 al. 1; design §3.2 « per the clause », §7.4), posted once at the
        acceleration on principal and échu interest (§3.3 #1; review round 3)."""
        if charge.get("requires_term") != CONTRACTUAL_INDEMNITY_CLAUSE:
            self.add(
                "contractual_indemnity_clause",
                (*path, "requires_term"),
                f"{_CLAUSE}: the charge needs `requires_term: {CONTRACTUAL_INDEMNITY_CLAUSE}`"
                f" (design §7.4), not {charge.get('requires_term')!r}",
            )
        self._once_at_acceleration(charge, path, _CONTRACTUAL_ONCE)
        pct = charge.get("percent_of")
        if "amount" in charge or not isinstance(pct, dict):
            where: Path_ | None = (*path, "amount") if "amount" in charge else path
        elif "percent" in pct:
            where = (*path, "percent_of", "percent")
        elif pct.get("term") != CONTRACTUAL_INDEMNITY_PERCENT:
            where = (*path, "percent_of", "term")
        else:
            where = None
        if where is not None:
            self.add(
                "contractual_indemnity_amount",
                where,
                f"{_CLAUSE}: the amount is the clause's own percentage, `percent_of: {{term:"
                f" {CONTRACTUAL_INDEMNITY_PERCENT}, …}}`, never a figure the pack fixes",
            )
        if isinstance(pct, dict):
            self._contractual_indemnity_base(pct, (*path, "percent_of"))

    def _contractual_indemnity_base(self, pct: dict[str, Any], path: Path_) -> None:
        """Its base: principal and échu interest (design §3.3 #1, §7.4), read at the acceleration,
        where it is posted (review round 3)."""
        for j, code in enumerate(_list(pct.get("base"))):
            family = COMPONENTS.get(code) if isinstance(code, str) else None
            if family is not None and family not in CONTRACTUAL_INDEMNITY_BASE_FAMILIES:
                self.add(
                    "contractual_indemnity_amount",
                    (*path, "base", j),
                    f"{code} is of the family {family}: {_CONTRACTUAL_BASE}",
                )
        if pct.get("at_date") != "acceleration":
            self.add(
                "contractual_indemnity_amount",
                (*path, "at_date"),
                f"{_CONTRACTUAL_ONCE}: its base is read at the acceleration (`at_date:"
                f" acceleration`), not {pct.get('at_date')!r}",
            )

    def _d312_16(self, charge: dict[str, Any], path: Path_, *, declared: bool) -> None:
        """The D312-16 indemnity as the decree fixes it (design §3.1, §7.5; the base: OQ-5), by
        the contract's clause, never for an acceleration before our servicing start (design D8;
        review round 1, LAW-7)."""
        if declared:
            self._once_at_acceleration(charge, path, _ONCE["statutory_indemnity"])
            if charge.get("requires_term") != D312_16_CLAUSE:
                self.add(
                    "statutory_indemnity_amount",
                    (*path, "requires_term"),
                    f"{_D312_16}: by the contract's clause, `requires_term: {D312_16_CLAUSE}`, not"
                    f" {charge.get('requires_term')!r}",
                )
            if "acceleration_before_servicing_start" not in _list(charge.get("unless")):
                self.add(
                    "indemnity_frequency",
                    (*path, "unless"),
                    "D312-16 is never charged for an acceleration before our servicing start"
                    " (design D8): `unless: [acceleration_before_servicing_start, …]`",
                )
        pct = charge.get("percent_of")
        if not isinstance(pct, dict) or "percent" not in pct:
            self.add("statutory_indemnity_amount", path, _D312_16)
            return
        if not _decimal_is(pct["percent"], 8):
            self.add(
                "statutory_indemnity_amount",
                (*path, "percent_of", "percent"),
                f"{_D312_16}: 8 %, not {pct['percent']!r}",
            )
        if pct.get("base") != "capital_after_last_due_instalment":
            self.add(
                "statutory_indemnity_amount",
                (*path, "percent_of", "base"),
                f"{_D312_16}: base capital_after_last_due_instalment, not {pct.get('base')!r}",
            )
        if pct.get("at_date") != "acceleration":
            self.add(
                "statutory_indemnity_amount",
                (*path, "percent_of", "at_date"),
                f"{_D312_16}: the capital at the acceleration (`at_date: acceleration`; OQ-5),"
                f" not {pct.get('at_date')!r}",
            )

    def _once_at_acceleration(self, charge: dict[str, Any], path: Path_, why: str) -> None:
        """An indemnity posted once, at the acceleration: `at: {event: acceleration}`, never per
        item (`per: claim_item`) nor on an item condition (`when`). D312-16 (design §3.1, §7.5) and
        the contract's indemnity (design §3.2 « One-off », §7.4; review round 3)."""
        if charge.get("at") != {"event": "acceleration"}:
            self.add(
                "indemnity_frequency",
                (*path, "at"),
                f"{why}: `at: {{event: acceleration}}`, not {charge.get('at')!r}",
            )
        if charge.get("per") == "claim_item":
            self.add(
                "indemnity_frequency",
                (*path, "per"),
                f"{why}: never per item (`per: claim_item`)",
            )
        if "when" in charge:
            self.add(
                "indemnity_frequency",
                (*path, "when"),
                f"{why}: never on an item condition (`when: {charge['when']}`)",
            )

    # rule 5
    def capitalisation(self) -> None:
        cap = self.doc.get("capitalisation")
        if not isinstance(cap, dict):
            return
        self._require_ref(cap, ("capitalisation",))
        if self.regime is None:
            return  # pack_code names it
        if self.regime in NO_CAPITALISATION:
            why = (
                "consumer credit and mortgage (Cass. 1re civ. 9 févr. 2012; INT-06)"
                if self.regime in CONSUMER_CREDIT
                else "B2B in v1 (OQ-55)"
            )
            self.add(
                "capitalisation_forbidden",
                ("capitalisation",),
                f"capitalisation is false for {self.regime}: none for {why}",
            )
            return
        postable = REGIME_WHITELIST[self.regime]
        if "capitalised_interest" not in postable or "capitalised_interest" not in _dict(
            self.doc.get("components")
        ):
            self.add(
                "capitalisation_forbidden",
                ("capitalisation",),
                "capitalisation moves interest into capitalised_interest, which"
                f" {self.regime} cannot post or the pack does not declare (design §5.3)",
            )
            return
        # where the regime may capitalise (professional credit): design §3.1, §3.3 #2
        if "collective_proceeding_opened" not in _list(cap.get("never_after")):
            self.add(
                "capitalisation_forbidden",
                ("capitalisation", "never_after"),
                "never_after names collective_proceeding_opened: after an opening judgment"
                " « […] les intérêts échus de ces créances ne peuvent produire des intérêts. »"
                " (C. com. L622-28)",
            )
        if cap.get("requires_term") != "contract_terms.capitalisation_clause":
            self.add(
                "capitalisation_forbidden",
                ("capitalisation", "requires_term"),
                "requires_term is contract_terms.capitalisation_clause: interest bears interest"
                " « […] si le contrat l'a prévu […] » (C. civ. 1343-2; a judgment's is hors"
                " calcul)",
            )
        start = _dict(self.doc.get("coverage")).get("contract_date_from")
        if not (
            isinstance(start, str)
            and _ISO_DATE.match(start)
            and start >= CAPITALISATION_CONTRACTS_FROM
        ):
            self.add(
                "capitalisation_forbidden",
                ("coverage", "contract_date_from"),
                f"a capitalising pack covers contracts from {CAPITALISATION_CONTRACTS_FROM} only"
                f" (coverage.contract_date_from, not {start!r}): ord. 2016-131 art. 9 keeps"
                " earlier contracts under the old art. 1154, which is not encoded (design §3.1)",
            )

    # rule 8
    def allocation(self) -> None:
        alloc = self.doc.get("allocation")
        if not isinstance(alloc, dict):
            return
        self._require_ref(alloc, ("allocation",))
        for key in alloc:
            if key not in ALLOCATION_KEYS:
                self.add(
                    "allocation_order",
                    ("allocation", key),
                    f"`{key}` is not an allocation key ({sorted(ALLOCATION_KEYS)}):"
                    " interest is paid first"
                    " and nothing can order principal before it (C. civ. 1343-1; Policy.from_json)",
                )
        if self.regime in LOAN_REGIMES and alloc.get("not_yet_due_capital") != (
            "held_until_acceleration"
        ):
            self.add(
                "not_yet_due_capital",
                ("allocation",),
                "a loan's capital not yet due is held until an effective acceleration: « before"
                " acceleration, capital not yet due is not passed to the waterfall (held for ops) »"
                " (design §2.2 #17): `not_yet_due_capital: held_until_acceleration`",
            )
        rank = _dict(alloc.get("accessory_rank")).get("default", "before_principal")
        unclassified = alloc.get("unclassified", "last")
        with contextlib.suppress(
            PolicyError
        ):  # a value outside the vocabulary: the schema names it
            Policy(accessory_rank=str(rank), unclassified=str(unclassified))

    # rule 11
    def limitation(self) -> None:
        rules_ = _list(self.doc.get("limitation"))
        forclusions = [r for r in rules_ if _dict(r).get("kind") == "forclusion"]
        if self.regime in CONSUMER_INSTALMENT_REGIMES and len(forclusions) != 1:
            self.add(
                "forclusion_required",
                ("limitation",),
                "« Les actions en paiement engagées devant lui à l'occasion de la défaillance de"
                " l'emprunteur doivent être formées dans les deux ans de l'événement qui leur a"
                " donné naissance à peine de forclusion. » (C. conso R312-35): exactly one"
                f" forclusion, not {len(forclusions)}",
            )
        for i, rule in enumerate(rules_):
            r = _dict(rule)
            self._require_ref(rule, ("limitation", i))
            self._prescription_kind(i, r)
            if r.get("kind") == "forclusion":
                for j, what in enumerate(_list(r.get("interrupted_by"))):
                    if what == "acknowledgement":
                        self.add(
                            "forclusion_acknowledgement",
                            ("limitation", i, "interrupted_by", j),
                            "an acknowledgement interrupts a prescription, never a forclusion"
                            " (C. civ. 2220, 2240)",
                        )
                for j, what in enumerate(_list(r.get("restart_after"))):
                    where: Path_ = ("limitation", i, "restart_after", j)
                    if what == "acknowledgement":
                        self.add(
                            "forclusion_acknowledgement",
                            where,
                            "a forclusion restarted from an acknowledgement is interrupted by it:"
                            " an acknowledgement interrupts a prescription, never a forclusion"
                            " (C. civ. 2220, 2240)",
                        )
                    elif isinstance(what, str) and what not in FORCLUSION_RESTARTS:
                        self.add(
                            "forclusion_restart",
                            where,
                            f"{what}: a forclusion's start moves only after a rescheduling or a"
                            " plan or measures (C. conso R312-35 « […] le premier incident non"
                            " régularisé intervenu après le premier aménagement ou"
                            " rééchelonnement conclu entre les intéressés ou après adoption du"
                            " plan conventionnel de redressement […] »); a court claim"
                            " interrupts it, never restarts it: `interrupted_by`"
                            f" ({_C_CIV_2241})",
                        )
                if self.regime in CONSUMER_INSTALMENT_REGIMES:
                    self._consumer_forclusion(i, r)
            elif r.get("kind") == "prescription":
                {
                    "commercial_b2b": self._b2b_prescription,
                    "consumer_b2c": self._b2c_prescription,
                    "professional_credit": self._professional_prescription,
                }.get(self.regime or "", lambda _i, _r: None)(i, r)
                self._one_year_interruptions(i, r)
                for j, what in enumerate(_list(r.get("restart_after"))):
                    if isinstance(what, str) and what not in PRESCRIPTION_RESTARTS:
                        self.add(
                            "prescription_restart",
                            ("limitation", i, "restart_after", j),
                            f"{what}: a prescription runs anew only after a cause that interrupts"
                            " it, an acknowledgement (C. civ. 2240 « La reconnaissance par le"
                            " débiteur du droit de celui contre lequel il prescrivait interrompt le"
                            f" délai de prescription. ») or a court claim ({_C_CIV_2241}); a"
                            " restart is an interruption (C. civ. 2231 « […] fait courir un nouveau"
                            " délai de même durée que l'ancien. »)",
                        )
            self._limitation_name(i, r)

    def _consumer_forclusion(self, i: int, r: dict[str, Any]) -> None:
        """A consumer instalment loan's forclusion is R312-35's (M3b-4, plan §3): two years citing
        it, from its two anchors exactly, restarted after its two events, both listed."""
        where: Path_ = ("limitation", i)
        listed = [x for x in _list(r.get("restart_after")) if isinstance(x, str)]
        missing = [x for x in CONSUMER_FORCLUSION_RESTARTS if x not in listed]
        # one error per cause: a restart R312-35 does not name is already refused by its index
        if missing and all(x in FORCLUSION_RESTARTS for x in listed):
            self.add(
                "forclusion_restart",
                (*where, "restart_after"),
                "R312-35 moves the start after « […] le premier aménagement ou rééchelonnement"
                " conclu entre les intéressés ou après adoption du plan conventionnel de"
                " redressement […] » and the measures: `restart_after:"
                f" {list(CONSUMER_FORCLUSION_RESTARTS)}`, {missing} missing",
            )
        # review round 2: interrupted by a court claim (C. civ. 2241); an acknowledgement listed
        # there is refused by `forclusion_acknowledgement`
        if "court_claim_filed" not in _list(r.get("interrupted_by")):
            self.add(
                "forclusion_interruption",
                (*where, "interrupted_by"),
                f"{_C_CIV_2241}: a consumer instalment loan's forclusion is interrupted by a court"
                " claim, `interrupted_by: [court_claim_filed]`",
            )
        raw = r.get("from")
        froms: list[Any] = raw if isinstance(raw, list) else [raw]
        if len(froms) != len(CONSUMER_FORCLUSION_ANCHORS) or set(froms) != set(
            CONSUMER_FORCLUSION_ANCHORS
        ):
            self.add(
                "forclusion_anchors",
                (*where, "from"),
                "R312-35's events for an instalment loan are « le non-paiement des sommes dues à"
                " la suite de la résiliation du contrat ou de son terme » and « ou le premier"
                " incident de paiement non régularisé », the earlier:"
                f" `from: {list(CONSUMER_FORCLUSION_ANCHORS)}`, not {r.get('from')!r}",
            )
        if r.get("period") != CONSUMER_FORCLUSION:
            self.add(
                "statutory_constant",
                (*where, "period"),
                "« […] doivent être formées dans les deux ans de l'événement qui leur a donné"
                " naissance à peine de forclusion. » (C. conso R312-35): `period:"
                f" {CONSUMER_FORCLUSION}`, not {r.get('period')!r}",
            )
            return
        urls = [
            str(_dict(self.references.get(key)).get("url", "")).rstrip("/")
            for _, key in _refs(r.get("ref"))
            if isinstance(key, str)
        ]
        if not any(u.endswith(f"/{CONSUMER_FORCLUSION_TEXT}") for u in urls):
            self.add(
                "statutory_constant",
                (*where, "ref"),
                "a consumer instalment loan's two years are C. conso R312-35's: cite it",
            )

    def _limitation_name(self, i: int, r: dict[str, Any]) -> None:
        """What names a line on the fact form is the pack's (carried from M3b-2's cb9cb7b, PR #59's
        copy fixes 328c838; the verifier's lows on it fixed): the texts that state its period
        (`basis`, alternatives — C. com. L110-4 I « […] entre commerçants ou entre commerçants et
        non-commerçants […] » or, between two non-commerçants, C. civ. 2224, the same five years)
        and, when it covers only some claims, those claims as one of those texts words them
        (`scope_fr`: C. postes et comm. électr. L34-2 al. 2 « […] des prestations de communications
        électroniques d'un opérateur […] »). The basis is led by the line's first reference — the
        key the golden harness matches a line by — cites nothing the line does not, and each of its
        texts states the line's period; the scope is quoted, never paraphrased. A prescription's
        and a forclusion's alike. Runs before the JSON Schema: any shape is refused by name, never
        an exception."""
        cited = [key for _, key in _refs(r.get("ref")) if isinstance(key, str)]
        basis = r.get("basis")
        texts = cited[:1]
        if isinstance(basis, list) and basis:
            if not cited:
                self.add(
                    "limitation_basis",
                    ("limitation", i, "basis"),
                    "a line is named by texts it cites, led by its first reference: it cites none"
                    " (`ref`)",
                )
            elif basis[0] != cited[0]:
                self.add(
                    "limitation_basis",
                    ("limitation", i, "basis"),
                    f"a line is named first by its first reference ({cited[0]!r}, the text that"
                    " states its period, which the golden harness matches it by), not"
                    f" {basis[0]!r}",
                )
            texts = []
            for j, key in enumerate(basis):
                if key not in cited:
                    self.add(
                        "limitation_basis",
                        ("limitation", i, "basis", j),
                        f"{key!r}: a line is named only by texts it cites (`ref`: {cited})",
                    )
                    continue
                texts.append(key)
                self._basis_states_period(i, j, r.get("period"), key)
        scope = r.get("scope_fr")
        if isinstance(scope, str):
            self._scope(i, scope, texts, r.get("period"))

    def _basis_states_period(self, i: int, j: int, period: Any, key: str) -> None:
        if not isinstance(period, str) or _PERIOD.fullmatch(period) is None:
            return  # the schema names a period that is not P<n>Y
        if not states_period(period, self._quote(key)):
            n = int(period[1:-1])
            words = f"{PERIOD_WORDS.get(n, n)} {'an' if n == 1 else 'ans'}"
            self.add(
                "limitation_basis_period",
                ("limitation", i, "basis", j),
                f"{key!r}: a line is named by texts that state its period, `{period}` (« {words} »"
                " or its digits, in the text's quote), and this one does not (an interruption's"
                " text, C. civ. 2240, states none; a text of another period names another line)",
            )

    def _scope(self, i: int, scope: str, texts: list[str], period: Any) -> None:
        where: Path_ = ("limitation", i, "scope_fr")
        words = scope.split()
        first = words[0] if words else ""
        if not any(whole_word_span(scope, self._quote(key)) for key in texts):
            self.add(
                "limitation_scope",
                where,
                f"{scope!r}: a line's scope is word for word, in whole words, a span of the quote"
                f" of a text of its basis ({', '.join(texts) or 'none cited'}; else its first"
                " reference), never a paraphrase",
            )
        elif not (first in SCOPE_OPENERS or first.startswith(SCOPE_ELIDED_OPENER)):
            self.add(
                "limitation_scope",
                where,
                f"{scope!r}: a scope is printed after the period, as the complement of"
                " « prescription » or « forclusion » (« prescription d'un an des prestations […]"
                " »):"
                " it opens with « de », « des », « du », « d' » or « pour »",
            )
        elif len(words) < SCOPE_MIN_WORDS:
            self.add(
                "limitation_scope",
                where,
                f"{scope!r}: a scope names a class of claims, three words or more (a preposition"
                " or article, a noun and what qualifies it)",
            )
        elif isinstance(period, str) and states_period(period, scope):
            self.add(
                "limitation_scope",
                where,
                f"{scope!r}: a scope names the claims, not the period (`{period}`, printed before"
                " it)",
            )

    def _quote(self, key: str) -> str:
        return str(_dict(self.references.get(key)).get("quote", ""))

    def _b2b_prescription(self, i: int, r: dict[str, Any]) -> None:
        """A B2B prescription is one of its texts', citing it (M3b-1 review round 2): « […] se
        prescrivent par cinq ans […] » (C. com. L110-4 I), or, for the sums due for an operator's
        electronic communications services, its professional customers' too (Cass. com. 4 déc.
        2024, 23-18.743), one year « […] à compter de la date de leur exigibilité. » (C. postes et
        comm. électr. L34-2 al. 2): from the due date."""
        period = r.get("period")
        if not isinstance(period, str) or period not in B2B_PRESCRIPTIONS:
            self.add(
                "statutory_constant",
                ("limitation", i, "period"),
                "« […] se prescrivent par cinq ans […] » (C. com. L110-4 I; C. civ. 2224); « […]"
                " les"
                " sommes dues en paiement des prestations de communications électroniques d'un"
                " opérateur […] dans un délai d'un an courant à compter de la date de leur"
                " exigibilité. » (C. postes et comm. électr. L34-2 al. 2; its professional"
                " customers too: Cass. com. 4 déc. 2024, 23-18.743):"
                f" `period: {B2B_PRESCRIPTION}` or `P1Y`, not {period!r}",
            )
            return
        text, anchors = B2B_PRESCRIPTIONS[period]
        urls = [
            str(_dict(self.references.get(key)).get("url", "")).rstrip("/")
            for _, key in _refs(r.get("ref"))
            if isinstance(key, str)
        ]
        if not any(u.endswith(f"/{text}") for u in urls):
            self.add(
                "statutory_constant",
                ("limitation", i, "ref"),
                f"`period: {period}` is the text's at …/{text} (five years: C. com. L110-4 I; one"
                " year: C. postes et comm. électr. L34-2, the sums due for an operator's electronic"
                " communications services): cite it",
            )
        froms = r.get("from") if isinstance(r.get("from"), list) else [r.get("from")]
        if anchors is not None and froms != list(anchors):
            self.add(
                "statutory_constant",
                ("limitation", i, "from"),
                "« […] dans un délai d'un an courant à compter de la date de leur exigibilité. »"
                " (C. postes et comm. électr. L34-2 al. 2):"
                f" `from: {list(anchors)}`, not {r.get('from')!r}",
            )

    def _prescription_kind(self, i: int, r: dict[str, Any]) -> None:
        """A B2B or B2C line is a prescription (M3b-2 review round 1, LAW-6): each text of those
        packs states one (`PRESCRIPTION_ONLY_REGIMES`), so a line declared a forclusion — which
        the period and anchor checks of `_b2b_prescription` and `_b2c_prescription` do not read —
        is refused."""
        if self.regime not in PRESCRIPTION_ONLY_REGIMES or r.get("kind") != "forclusion":
            return
        texts = (
            "« L'action des professionnels, pour les biens ou les services qu'ils fournissent aux"
            " consommateurs, se prescrit par deux ans. » (C. conso L218-2)"
            if self.regime == "consumer_b2c"
            else "« […] se prescrivent par cinq ans […] » (C. com. L110-4 I)"
        )
        self.add(
            "statutory_constant",
            ("limitation", i, "kind"),
            f"{texts}; « La prescription est acquise […] » (C. postes et comm. électr. L34-2 al."
            " 2): every line of this pack is a prescription, `kind: prescription`, not"
            " 'forclusion'",
        )

    def _one_year_interruptions(self, i: int, r: dict[str, Any]) -> None:
        """L34-2's year (`P1Y`, B2B and B2C) is interrupted only by a court claim and restarts
        after nothing else (`ONE_YEAR_INTERRUPTIONS`; M3b-2 review round 1, ENG-4): an
        acknowledgement would push the year out, claiming more than OQ-105's default."""
        if self.regime not in PRESCRIPTION_ONLY_REGIMES or r.get("period") != "P1Y":
            return
        why = (
            "« […] la prescription ainsi que le délai pour agir sont interrompus par une citation"
            " en justice, même en référé, un commandement ou une saisie signifiés à celui qu'on"
            " veut empêcher de prescrire et que cette énumération est limitative […] » (Cass. 2e"
            " civ. 14 mai 2009, 08-17.063, on C. postes et comm. électr. L34-2's year); an"
            " acknowledgement (C. civ. 2240) is not counted, OQ-105's conservative default"
        )
        for j, what in enumerate(_list(r.get("interrupted_by"))):
            if what not in ONE_YEAR_INTERRUPTIONS:
                self.add(
                    "statutory_constant",
                    ("limitation", i, "interrupted_by", j),
                    f"{why}: `interrupted_by: [court_claim_filed]`, not {what!r}",
                )
        for j, what in enumerate(_list(r.get("restart_after"))):
            self.add(
                "statutory_constant",
                ("limitation", i, "restart_after", j),
                f"{why}: the year restarts after nothing but the court claim that interrupts it,"
                f" no `restart_after` ({what!r})",
            )

    def _professional_prescription(self, i: int, r: dict[str, Any]) -> None:
        """A professional loan's prescription is L110-4's (M3b-3): « I.-Les obligations nées à
        l'occasion de leur commerce entre commerçants ou entre commerçants et non-commerçants se
        prescrivent par cinq ans si elles ne sont pas soumises à des prescriptions spéciales plus
        courtes. » (C. com. L110-4 I), citing it, from the earlier of the first unpaid instalment
        the replay finds and the acceleration (OQ-107's conservative default; review round 1,
        VAL-1: a later start would claim more)."""
        if r.get("period") != PROFESSIONAL_PRESCRIPTION:
            self.add(
                "statutory_constant",
                ("limitation", i, "period"),
                "« […] se prescrivent par cinq ans si elles ne sont pas soumises à des"
                " prescriptions spéciales plus courtes. » (C. com. L110-4 I): `period:"
                f" {PROFESSIONAL_PRESCRIPTION}`, not {r.get('period')!r}",
            )
            return
        urls = [
            str(_dict(self.references.get(key)).get("url", "")).rstrip("/")
            for _, key in _refs(r.get("ref"))
            if isinstance(key, str)
        ]
        if not any(u.endswith("/code-de-commerce/l110-4") for u in urls):
            self.add(
                "statutory_constant",
                ("limitation", i, "ref"),
                "a professional loan's five years are C. com. L110-4 I's: cite it",
            )
        anchors = _list(r.get("from"))
        if sorted(map(str, anchors)) != sorted(PROFESSIONAL_PRESCRIPTION_FROM):
            self.add(
                "statutory_constant",
                ("limitation", i, "from"),
                "a professional loan's five years run from the earlier of the first unpaid"
                " instalment the replay finds and the acceleration, the conservative default"
                f" (OQ-107): `from: {list(PROFESSIONAL_PRESCRIPTION_FROM)}`, not {anchors!r}",
            )

    def _b2c_prescription(self, i: int, r: dict[str, Any]) -> None:
        """A B2C prescription is one of its texts', citing it (M3b-2): « […] se prescrit par deux
        ans. » (C. conso L218-2), from the item's issue or due date (OQ-104: the start is « la date
        de la connaissance des faits qui permet au professionnel d'exercer son action », Cass. 1re
        civ. 19 mai 2021 pt 7, which the file does not hold); or, for the sums due for an
        operator's electronic communications services, one year « […] à compter de la date de leur
        exigibilité. » (C. postes et comm. électr. L34-2 al. 2): from the due date. An anchor that
        is not a name is refused by name, never a crash (review round 1, ENG-3)."""
        period = r.get("period")
        if not isinstance(period, str) or period not in B2C_PRESCRIPTIONS:
            self.add(
                "statutory_constant",
                ("limitation", i, "period"),
                "« L'action des professionnels, pour les biens ou les services qu'ils fournissent"
                " aux consommateurs, se prescrit par deux ans. » (C. conso L218-2); « […] dans un"
                " délai d'un an courant à compter de la date de leur exigibilité. » (C. postes et"
                f" comm. électr. L34-2 al. 2): `period: P2Y` or `P1Y`, not {period!r}",
            )
            return
        text, allowed, exact = B2C_PRESCRIPTIONS[period]
        if not self._cites(r.get("ref"), text):
            self.add(
                "statutory_constant",
                ("limitation", i, "ref"),
                f"`period: {period}` is the text's at …/{text} (two years: C. conso L218-2; one"
                " year: C. postes et comm. électr. L34-2, the sums due for an operator's"
                " electronic communications services): cite it",
            )
        raw = r.get("from")
        froms: list[Any] = raw if isinstance(raw, list) else [raw]
        if exact is not None and froms != list(exact):
            self.add(
                "statutory_constant",
                ("limitation", i, "from"),
                "« […] dans un délai d'un an courant à compter de la date de leur exigibilité. »"
                " (C. postes et comm. électr. L34-2 al. 2):"
                f" `from: {list(exact)}`, not {r.get('from')!r}",
            )
        elif [f for f in froms if not isinstance(f, str) or f not in allowed]:
            self.add(
                "statutory_constant",
                ("limitation", i, "from"),
                "two years from « […] la date de la connaissance des faits qui permet au"
                " professionnel d'exercer son action, laquelle peut être caractérisée par"
                " l'achèvement des travaux ou l'exécution des prestations. » (Cass. 1re civ. 19 mai"
                " 2021, 20-12.520, pt 7): the file holds neither, so the line runs from"
                f" {sorted(allowed)} (OQ-104), not {r.get('from')!r}",
            )

    # rule 12
    def conventions(self) -> None:
        conv = _dict(self.doc.get("conventions"))
        if self.regime == "commercial_b2b" and conv.get("first_day_offset") != B2B_FIRST_DAY_OFFSET:
            self.add(
                "statutory_constant",
                ("conventions", "first_day_offset"),
                "penalties are « […] exigibles le jour suivant la date de règlement figurant sur la"
                " facture […] »"
                f" (C. com. L441-10 II): `first_day_offset: {B2B_FIRST_DAY_OFFSET}`, not"
                f" {conv.get('first_day_offset')!r} (a golden case may still test another"
                " convention)",
            )
        if self.regime not in CONSUMER_DEBTORS:
            return
        year = conv.get("year")
        if year in DAY_COUNTS_360:
            self.add(
                "consumer_360_basis",
                ("conventions", "year"),
                f"{year}: interest for a consumer is computed on the calendar year"
                " (Cass. 1re civ. 19 juin 2013; design §7.6 rule 12)",
            )
        if self.regime in CONSUMER_CREDIT and "conventions" in self.doc:
            refused = set(_list(conv.get("refuse_day_counts")))
            missing = sorted(DAY_COUNTS_360 - refused)
            if missing:
                self.add(
                    "consumer_360_basis",
                    ("conventions", "refuse_day_counts"),
                    f"a consumer credit pack refuses every 360-day contract basis;"
                    f" missing {missing}",
                )

    # rule 13 (indices)
    def indices(self) -> None:
        for path, value in _walk(self.doc):
            if isinstance(value, dict) and "index" in value:
                name = value["index"]
                if isinstance(name, str) and not resolve_index(name, value.get("category")):
                    self.add(
                        "index_unknown",
                        (*path, "index"),
                        f"{name!r} is not a rate index (legal_rate with its category, ecb_mro)",
                    )


_RECOVERY_FEE = (
    "no recovery fee exists: costs of recovery without an enforceable title stay with the creditor"
    " (CPCE L111-8 al. 2; CPCE-09)"
)
_COST_CHARGE = (
    "no pack rule posts a cost. A charge posts an indemnity only; a cost is posted only from an act"
    " with its evidence (M3a-3, LG009), never from a pack amount: « Les frais de recouvrement"
    " entrepris sans titre exécutoire restent à la charge du créancier […] » (CPCE L111-8 al. 2);"
    " « […] à l'exclusion de tout remboursement forfaitaire de frais de recouvrement. »"
    " (C. conso L312-38; design §3.1: nothing posts to them in M3)"
)
_D312_16 = (
    "the D312-16 indemnity is « […] une indemnité égale à 8 % du capital restant dû à la date de la"
    ' défaillance. »: `percent_of: {percent: "8", base: capital_after_last_due_instalment,'
    " at_date: acceleration}` (design §7.5, OQ-5); another figure needs its text and an engine"
    " change"
)
_C_CIV_2241 = (
    "C. civ. 2241 « La demande en justice, même en référé, interrompt le délai de prescription"
    " ainsi que le délai de forclusion. »"
)
_CLAUSE = (
    "a contractual indemnity exists only by the contract's clause, in evidence, and is the sum it"
    " stipulates: « Lorsque le contrat stipule que celui qui manquera de l'exécuter paiera une"
    " certaine somme à titre de dommages et intérêts, il ne peut être alloué à l'autre partie une"
    " somme plus forte ni moindre. » (C. civ. 1231-5 al. 1)"
)
_CONTRACTUAL_ONCE = (
    "the contract's indemnity is one sum, posted once at the acceleration (design §3.2"
    " « One-off », §7.4 `at: {event: acceleration}`): the sum the clause stipulates, « […] il ne"
    " peut être alloué à l'autre partie une somme plus forte ni moindre. » (C. civ. 1231-5 al. 1)"
)
_CONTRACTUAL_BASE = (
    "a contractual indemnity's base holds principal and échu interest only (design §3.3 #1"
    " « Percentage-charge bases […] may include échu interest »; §7.4 `base: [principal,"
    " contractual_interest]`), never the indemnity itself, another indemnity, a cost or the"
    " seller's unclassified openings (founder question 5: the base read from the clause, §5.2)"
)
#: Why an indemnity is posted by one charge (design §3.1; review round 2).
_ONCE: Mapping[str, str] = {
    "b2b_flat_indemnity": (
        "the €40 is owed once per late claim item, « […] pour chaque paiement non effectué à"
        " l'échéance […] » (CJUE C-370/21 pt 26; pt 25 « […] est exigible pour chaque tranche de"
        " paiement non réglée à l'échéance. »; OQ-56)"
    ),
    "statutory_indemnity": (
        "D312-16 is one indemnity, owed « Lorsque le prêteur exige le remboursement immédiat […] »"
        " (the acceleration)"
    ),
    "contractual_indemnity": _CLAUSE,
}


def _decimal_is(value: Any, n: int) -> bool:
    """A rate string equal to n (« 8 », « 8.0 »), compared exactly (no float)."""
    if not isinstance(value, str):
        return False
    try:
        return Decimal(value) == n
    except InvalidOperation:
        return False


def _is_legal_rate(rate: Any) -> bool:
    r = _dict(rate)
    return set(r) <= {"index", "category", "per"} and r.get("index") == "legal_rate"


def resolve_index(name: str, category: Any) -> tuple[str, ...]:
    """The public.rate_index codes an index of the vocabulary reads (empty: unknown). `legal_rate`
    with category `creditor` reads the category of the owner at each day (CMF L313-2), so both."""
    if name == "legal_rate":
        codes = {
            "creditor": ("legal_rate_consumer_creditor", "legal_rate_other"),
            "consumer_creditor": ("legal_rate_consumer_creditor",),
            "other": ("legal_rate_other",),
        }.get(category if isinstance(category, str) else "", ())
    elif name == "ecb_mro":
        codes = ("ecb_mro",)
    else:
        codes = ()
    return tuple(c for c in codes if c in INDICES)


def _indices(content: Mapping[str, Any]) -> tuple[str, ...]:
    out: set[str] = set()
    for _path, value in _walk(dict(content)):
        if isinstance(value, dict) and isinstance(value.get("index"), str):
            out.update(resolve_index(value["index"], value.get("category")))
    return tuple(sorted(out))


# -- reading a file -------------------------------------------------------------------------------


def _schema_errors(doc: Any, schema: Mapping[str, Any], errors: _Errors) -> None:
    validator = jsonschema.Draft202012Validator(schema, format_checker=jsonschema.FormatChecker())
    for err in sorted(
        validator.iter_errors(doc), key=lambda e: (list(map(str, e.absolute_path)), e.message)
    ):
        errors.add("schema", tuple(err.absolute_path), err.message)


def _without(doc: Any, keys: frozenset[str]) -> Any:
    """A copy without these keys anywhere (what the semantic rules already named, so the schema does
    not name it twice)."""
    if isinstance(doc, dict):
        return {k: _without(v, keys) for k, v in doc.items() if k not in keys}
    if isinstance(doc, list):
        return [_without(v, keys) for v in doc]
    return doc


def parse_text(
    text: str,
    file: str,
    *,
    schema: Mapping[str, Any],
    open_questions: Iterable[str],
    source_path: str | None = None,
) -> Pack:
    """One pack file (`file`: its path as reported, `<pack>/<effective_from>.r<revision>.yaml`),
    validated; refused with every reason found (`RulePackInvalid`)."""
    errors = _Errors(file)
    try:
        node, anchored = _compose(text)
    except (yaml.YAMLError, RecursionError) as exc:
        errors.add("yaml_syntax", (), f"not YAML ({exc})")
        raise RulePackInvalid(errors.items) from exc
    if node is None:
        errors.add("yaml_syntax", (), "empty")
        raise RulePackInvalid(errors.items)
    _Scan(errors, anchored).node(node, ())
    if errors.items:
        raise RulePackInvalid(errors.items)
    try:
        raw = yaml.safe_load(text)
    except (yaml.YAMLError, ValueError, TypeError, RecursionError) as exc:
        # the scan above refuses what PyYAML cannot construct; should it miss a case, the file is
        # still refused with a named error, never a traceback
        errors.add("yaml_syntax", (), f"not readable as a pack ({exc})")
        raise RulePackInvalid(errors.items) from exc
    doc = canonical(raw)
    if isinstance(doc, dict):
        _Checker(doc, errors, frozenset(open_questions)).run()
    _schema_errors(_without(doc, STATUS_KEYS | {"recovery_fee"}), schema, errors)
    if errors.items or not isinstance(doc, dict):
        raise RulePackInvalid(errors.items)
    return _pack(doc, text, source_path or f"worker/rule_packs/{file}")


def _pack(doc: dict[str, Any], text: str, source_path: str) -> Pack:
    claim_type, _, regime = str(doc["pack"]).partition(".")
    return Pack(
        code=doc["pack"],
        claim_type=claim_type,
        legal_regime=regime,
        label_fr=doc["label_fr"],
        effective_from=date.fromisoformat(doc["effective_from"]),
        revision=doc["revision"],
        applies_by=doc["applies_by"],
        content=copy.deepcopy(doc),
        compute_sha256=sha256(canonical_json(compute_view(doc))),
        document_sha256=sha256(text),
        indices=_indices(doc),
        components=tuple(sorted(_dict(doc.get("components")))),
        source_path=source_path,
    )


# -- the files of a directory (rule 13) -----------------------------------------------------------


def check_name(file: str, pack: Pack) -> PackError | None:
    """`<pack>/<effective_from>.r<revision>.yaml` names the pack and version the file holds."""
    want = f"{pack.code}/{pack.effective_from.isoformat()}.r{pack.revision}.yaml"
    if file != want:
        return PackError(
            "file_name",
            file,
            "",
            f"this file holds {pack.code} {pack.effective_from} r{pack.revision}:"
            f" it is named {want}",
        )
    return None


def check_set(versions: Sequence[tuple[str, Pack]]) -> list[PackError]:
    """Across the versions of each pack: a revision r > 1 follows r - 1 (revisions increase;
    versions of one pack never overlap: each applies from its effective_from to the next one's, and
    only revisions share a date)."""
    keys = {p.key for _f, p in versions}
    out = []
    for file, p in sorted(versions, key=lambda fp: fp[1].key):
        if p.revision > 1 and (p.code, p.effective_from, p.revision - 1) not in keys:
            out.append(
                PackError(
                    "revision_order",
                    file,
                    "revision",
                    f"r{p.revision} follows no r{p.revision - 1} of {p.code} {p.effective_from}:"
                    " revisions of a date are 1, 2, 3…",
                )
            )
    return out

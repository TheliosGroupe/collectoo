-- Rates 2027-H1 (ROADMAP M3-01; plan docs/design/m3a-1-plan.md §2.3 and §5 item 3; ADR-0015 « Rates (M3a-1) »).
-- Forward-only: two rows added to public.rate_value, nothing else changes.
--
-- The two legal interest rates of the first semester 2027 (CMF L313-2, D313-1-A), as set by article 1 of the « Arrêté
-- du 17 décembre 2026 relatif à la fixation du taux de l'intérêt légal » (JORF n°0300 du 24 décembre 2026, NOR
-- ECOT2635111A), in force on 1 January 2027 (its article 2).
--
-- Not here: the ECB rate on 1 January 2027 (C. com. L441-10 II). It is loaded only from its Official Journal C notice,
-- expected in the first days of January, by its own migration. Until then public.rate_semesters_missing names that
-- index alone for 2027-H1, and private.rate_at gives it no value for that semester.

-- BEGIN make rates (generated from worker/rate_tables by `make rates`; do not edit by hand)
insert into public.rate_value (id, rate_index, periodicity, valid_from, valid_to, revision,
  rate_percent, source_title, source_url, source_article, source_reference, source_published_on, source_quote,
  corrigendum_title, corrigendum_url, corrigendum_reference, corrigendum_published_on, corrigendum_quote,
  note, read_on, supersedes_id, reason)
values
  -- rate legal_rate_consumer_creditor 2027-01-01 r1
  ('e0172227-a210-5542-9b28-31213a2dac96', 'legal_rate_consumer_creditor', 'semester', '2027-01-01', '2027-07-01', 1, 7.57, 'Arrêté du 17 décembre 2026 relatif à la fixation du taux de l''intérêt légal', 'https://librejustice.fr/norm/fr/arrete-du-17-decembre-2026-relatif-a-la-fixation-du-taux-de-l-interet-legal', '1', 'JORF n°0300 du 24 décembre 2026, NOR ECOT2635111A', '2026-12-24', 'Pour le premier semestre 2027, le taux de l''intérêt légal est fixé :
1° Pour les créances des personnes physiques n''agissant pas pour des besoins professionnels : à 7,57 % ;
2° Pour tous les autres cas : à 3,33 %.', null, null, null, null, null, null, '2026-12-27', null, null),
  -- rate legal_rate_other 2027-01-01 r1
  ('fb495809-dd0c-5f18-8844-43e879e570c1', 'legal_rate_other', 'semester', '2027-01-01', '2027-07-01', 1, 3.33, 'Arrêté du 17 décembre 2026 relatif à la fixation du taux de l''intérêt légal', 'https://librejustice.fr/norm/fr/arrete-du-17-decembre-2026-relatif-a-la-fixation-du-taux-de-l-interet-legal', '1', 'JORF n°0300 du 24 décembre 2026, NOR ECOT2635111A', '2026-12-24', 'Pour le premier semestre 2027, le taux de l''intérêt légal est fixé :
1° Pour les créances des personnes physiques n''agissant pas pour des besoins professionnels : à 7,57 % ;
2° Pour tous les autres cas : à 3,33 %.', null, null, null, null, null, null, '2026-12-27', null, null);
-- END make rates

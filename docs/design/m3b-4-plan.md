# M3b-4 « consumer instalment loan » — plan (ROADMAP M3-11)

Design: `docs/design/m3-calculation.md` §3.1–§3.3 (consumer-loan column), §7.5, §7.6, §8.5–§8.6, §12 example 1, §14,
§17 row M3b-4, §19 (OQ-4, OQ-5, OQ-10, OQ-61, OQ-62, OQ-67), §20 (D8). ADR-0015. Base when written: M3b-3 `e145e0f` (branch
`claude/m3b-3-professional-loan`, on M3b-2 `c9429fc`, the M3b-1 follow-up `b0f1a49` and PR #59's `56a9308`); since
2026-12-29 its final head `92b16be` (§12, §13). The
rebuild brief's rules B1–B8 apply; B2 (notice readings), B3 (money pending), B6 (card) and B7 (the loan fact form) were
built by M3b-3 for every loan pack (`private.pack_reads_pending` and `isLoanPack` already name
`consumer_instalment_loan.*`): this slice gives them the consumer packs and adds what is the consumer's own.

Acceptance (§17 and the brief's C « M3b-4 »): example 1 to the cent under both conventions on the committed pack;
regime by contract date (2026-11-19 pre-CCD2, 2026-11-20 CCD2); no acceleration notice → nothing added; no indemnity
when accelerated before our cut-off; the whitelist guard; the capitalisation property; the forclusion date (R312-35:
its restarts, its two anchors, the first unregularised incident, returned payments); `notice_delay_not_assessed`;
D312-16's base, seller skip and clause « non »; OQ-112, OQ-113, OQ-115, OQ-118.

**Nothing is validated by this slice.** Both packs land TO VALIDATE (no `rule_pack_validation` row, `SIGNOFF.yaml`
unsigned): every figure reads « Calcul indicatif — barème à valider », never a balance owed. No ledger write.

## 1. The texts (read on LibreJustice on 2026-12-12, in the versions each line encodes)

Every quote is word for word; a cut is « […] ». The packs' quotes are spans of this table (`test_consumer_pack`). The
pre-CCD2 pack applies by contract date to contracts concluded from 2016-10-01 to 2026-11-19, the CCD2 pack from
2026-11-20; each article is read in the versions in force over its pack's span.

| Rule | Text (versions read) | Quoted |
|---|---|---|
| the regime by contract date: contracts « en cours au 20 novembre 2026 » keep the earlier texts (CCD-01) | Ord. n° 2025-880 du 3 septembre 2025, art. 99 (from 2025-09-05) | « I. - La présente ordonnance entre en vigueur le 20 novembre 2026. » · « Les contrats de crédit en cours au 20 novembre 2026 restent régis par les dispositions du code de la consommation et du code monétaire et financier dans leur rédaction antérieure à l'entrée en vigueur de la présente ordonnance. » |
| contracts before 2016-10-01 keep the old civil law (1231-5 and 1343-2 not theirs): outside coverage | Ord. n° 2016-131 du 10 février 2016, art. 9 (from 2016-10-01) | « Les contrats conclus avant cette date demeurent soumis à la loi ancienne, y compris pour leurs effets légaux et pour les dispositions d'ordre public. » |
| on default: the capital and the échus interest due at once; late interest at the loan's rate | C. conso L312-39 al. 1 (versions 2016-07-01 → 2016-10-09 and from 2016-10-10, the same words in al. 1; at 2026-11-20 LibreJustice lists no CCD2 version) | « En cas de défaillance de l'emprunteur, le prêteur peut exiger le remboursement immédiat du capital restant dû, majoré des intérêts échus mais non payés. Jusqu'à la date du règlement effectif, les sommes restant dues produisent les intérêts de retard à un taux égal à celui du prêt. » |
| the indemnity by the decree's scale, « sans préjudice » of the penalty rules (a notice: 1231-5 al. 5) | C. conso L312-39 al. 2 (from 2016-10-10; the 2016-07-01 → 2016-10-09 version reads « […] sans préjudice de l'application des articles 1152 et 1231 du code civil […] ») | « En outre, le prêteur peut demander à l'emprunteur défaillant une indemnité qui, dépendant de la durée restant à courir du contrat et sans préjudice de l'application de l'article 1231-5 du code civil, est fixée suivant un barème déterminé par décret. » |
| nothing else on default (the whitelist; costs only « frais taxables ») | C. conso L312-38 al. 1, 2 (one version, from 2016-07-01; unchanged at 2026-12-12) | « Aucune indemnité ni aucuns frais autres que ceux mentionnés aux articles L. 312-39 et L. 312-40 ne peuvent être mis à la charge de l'emprunteur dans les cas de défaillance prévus par ces articles. » · « Toutefois, le prêteur peut réclamer à l'emprunteur, en cas de défaillance de celui-ci, le remboursement des frais taxables qui lui ont été occasionnés par cette défaillance, à l'exclusion de tout remboursement forfaitaire de frais de recouvrement. » |
| (read, not encoded: a lease with an option to buy, not an instalment loan) | C. conso L312-40 (from 2016-10-10) | « En cas de défaillance dans l'exécution par l'emprunteur d'un contrat de location assorti d'une promesse de vente ou d'un contrat de location-vente, le prêteur est en droit d'exiger, outre la restitution du bien et le paiement des loyers échus et non réglés, une indemnité […] » |
| D312-16: 8 % of the capital remaining due at the default, once, at the acceleration | C. conso D312-16 (one version, from 2016-07-01; unchanged at 2026-12-12) | « Lorsque le prêteur exige le remboursement immédiat du capital restant dû en application de l'article L. 312-39, il peut demander une indemnité égale à 8 % du capital restant dû à la date de la défaillance. » |
| an indemnity only once put on notice | C. civ. 1231-5 al. 5 (one version, from 2016-10-01) | « Sauf inexécution définitive, la pénalité n'est encourue que lorsque le débiteur est mis en demeure. » |
| interest first; the rate in writing | C. civ. 1343-1 (one version, from 2016-10-01) | « Le paiement partiel s'impute d'abord sur les intérêts. » · « Le taux de l'intérêt conventionnel doit être fixé par écrit. Il est réputé annuel par défaut. » |
| the forclusion: two years from the event | C. conso R312-35 al. 1 (versions 2016-07-01 → 2019-12-31 « tribunal d'instance » and from 2020-01-01 « tribunal judiciaire »: the quoted words are the same in both; at 2026-12-12 no CCD2 version) | « Les actions en paiement engagées devant lui à l'occasion de la défaillance de l'emprunteur doivent être formées dans les deux ans de l'événement qui leur a donné naissance à peine de forclusion. » |
| its two anchors for an instalment loan | R312-35 al. 1 (both versions) | « le non-paiement des sommes dues à la suite de la résiliation du contrat ou de son terme » · « ou le premier incident de paiement non régularisé » |
| its two restarts | R312-35 al. 2 (both versions) | « Lorsque les modalités de règlement des échéances impayées ont fait l'objet d'un réaménagement ou d'un rééchelonnement, le point de départ du délai de forclusion est le premier incident non régularisé intervenu après le premier aménagement ou rééchelonnement conclu entre les intéressés ou après adoption du plan conventionnel de redressement prévu à l'article L. 732-1 ou après décision de la commission imposant les mesures prévues à l'article L. 733-1 ou la décision du juge de l'exécution homologuant les mesures prévues à l'article L. 733-7. » |
| a court claim interrupts the forclusion until the end of the instance; the prescription title governs no forclusion otherwise (an acknowledgement does not interrupt it) | C. civ. 2220, 2241 al. 1, 2242 (from 2008-06-19) | « Les délais de forclusion ne sont pas, sauf dispositions contraires prévues par la loi, régis par le présent titre. » · « La demande en justice, même en référé, interrompt le délai de prescription ainsi que le délai de forclusion. » · « L'interruption résultant de la demande en justice produit ses effets jusqu'à l'extinction de l'instance. » |
| (read; the prescription's, not the forclusion's) | C. civ. 2224, 2231, 2240 (from 2008-06-19) | « Les actions personnelles ou mobilières se prescrivent par cinq ans à compter du jour où le titulaire d'un droit a connu ou aurait dû connaître les faits lui permettant de l'exercer. » · « L'interruption efface le délai de prescription acquis. Elle fait courir un nouveau délai de même durée que l'ancien. » · « La reconnaissance par le débiteur du droit de celui contre lequel il prescrivait interrompt le délai de prescription. » |
| L722-14: admissibility stops interest and penalties | C. conso L722-14 (versions 2016-07-01 → 2017-12-31 and from 2018-01-01: the quoted words are the same; the list of measures that ends the stop differs) | « Les créances figurant dans l'état d'endettement du débiteur dressé par la commission ne peuvent produire d'intérêts ou générer de pénalités de retard à compter de la date de recevabilité […] » |
| measures: hors calcul (they impute on capital first) | C. conso L733-1 2° (versions 2016-07-01 → 2017-12-31, read 2026-12-13, and from 2018-01-01: the 2° reads the same) | « Imputer les paiements, d'abord sur le capital ; » |
| (read: the measures R312-35 names) | C. conso L732-1, L733-7 (from 2018-01-01) | « […] la commission s'efforce de concilier les parties en vue de l'élaboration d'un plan conventionnel de redressement approuvé par le débiteur et ses principaux créanciers. » · « La commission peut imposer que les mesures prévues aux articles L. 733-1 et L. 733-4 soient subordonnées à l'accomplissement par le débiteur d'actes propres à faciliter ou à garantir le paiement de la dette. » |
| interest forfeiture, pre-CCD2: hors calcul | C. conso L341-8 al. 1 (version 2016-07-01 → 2026-11-19) | « Lorsque le prêteur est déchu du droit aux intérêts dans les conditions prévues aux articles L. 341-1 à L. 341-7, l'emprunteur n'est tenu qu'au seul remboursement du capital suivant l'échéancier prévu, ainsi que, le cas échéant, au paiement des intérêts dont le prêteur n'a pas été déchu. » |
| interest forfeiture, CCD2 (L341-8 is about overdrafts from 2026-11-20): hors calcul | C. conso L341-4 (version from 2026-11-20; L341-8 from 2026-11-20 read too: « Le prêteur qui résilie ou réduit l'autorisation de découvert sans respecter les obligations prévues aux articles L. 312-90 et L. 312-91 est déchu du droit aux intérêts. ») | « Le prêteur qui n'a pas respecté le délai prévu au troisième alinéa de l'article L. 312-29 ou qui n'a pas informé l'emprunteur de ce délai est déchu du droit aux intérêts. » |
| (read: CCD2's forbearance, art. 38, an obligation before enforcement, not a calculation rule) | Ord. 2025-880 art. 38 (L312-35-1 from 2026-11-20) | « Le prêteur s'astreint à respecter un délai raisonnable avant d'engager une procédure d'exécution à l'encontre d'un emprunteur en difficulté financière et lui propose, s'il y a lieu, des mesures de renégociation tenant notamment compte de sa situation personnelle. » |
| a judgment: hors calcul | C. civ. 1231-7 al. 1 (from 2016-10-01) | « En toute matière, la condamnation à une indemnité emporte intérêts au taux légal même en l'absence de demande ou de disposition spéciale du jugement. » |
| a judge's delay with a reduced rate or capital first: hors calcul | C. civ. 1343-5 al. 2 (from 2016-10-01) | « Par décision spéciale et motivée, il peut ordonner que les sommes correspondant aux échéances reportées porteront intérêt à un taux réduit au moins égal au taux légal, ou que les paiements s'imputeront d'abord sur le capital. » |
| an opening judgment (an individual entrepreneur borrower) stops interest | C. com. L622-28 al. 1 (from 2016-10-01) | « Le jugement d'ouverture arrête le cours des intérêts légaux et conventionnels, ainsi que de tous intérêts de retard et majorations, à moins qu'il ne s'agisse des intérêts résultant de contrats de prêt conclus pour une durée égale ou supérieure à un an ou de contrats assortis d'un paiement différé d'un an ou plus. » |

Decisions, each read in full and described as it states its facts and holding:

| Decision | Facts and holding, as stated | Quoted |
|---|---|---|
| [Cass. 1re civ. 3 juin 2015, 14-15.655](https://librejustice.fr/decision/4RFRvshPTEfg) (publié; cassation) | A personal loan of 23 July 2009; the borrower stopped paying from June 2010; the lender relied on the acceleration by a registered letter of 16 January 2011, then sued; the court of appeal held that no stipulation required a prior notice. Cassation: absent an express stipulation dispensing the creditor from it, the acceleration needs a notice left without effect stating the delay. | « […] si le contrat de prêt d'une somme d'argent peut prévoir que la défaillance de l'emprunteur non commerçant entraînera la déchéance du terme, celle-ci ne peut, sauf disposition expresse et non équivoque, être déclarée acquise au créancier sans la délivrance d'une mise en demeure restée sans effet, précisant le délai dont dispose le débiteur pour y faire obstacle […] » |
| [Cass. 1re civ. 29 mai 2024, 23-12.904](https://librejustice.fr/decision/PI_N6W_wOwWZ) (publié; cassation partielle) | A mortgage loan of 18 July 2011; a notice of 30 March 2018 to regularise within fifteen days, then the acceleration on 5 June 2018 under a clause allowing it fifteen days after an unanswered notice; the court of appeal held the clause not abusive because the acceleration followed a notice stating the delay. Partial cassation (C. conso L132-1 old): such a clause without a reasonable notice period creates a significant imbalance. | « […] la clause qui prévoit la résiliation de plein droit du contrat de prêt après une mise en demeure de régler une ou plusieurs échéances impayées sans préavis d'une durée raisonnable, crée un déséquilibre significatif entre les droits et obligations des parties au détriment du consommateur ainsi exposé à une aggravation soudaine des conditions de remboursement […] » |
| [Cass. 1re civ. 23 juin 1993, 91-14.472](https://librejustice.fr/decision/hovxDP5fLQV-) (publié; rejet) | A life annuity's term of 1 May 1985 unpaid; a commandement of 7 May 1985 gave 30 days under the resolution clause; the delay « expirait le 6 juin 1985 »; the debtors gave their savings bank the transfer order on 5 June; the sum was credited on 11 June to the account of the persons « qui avaient reçu mandat de percevoir cette somme »; the court of appeal found the resolution; the Cour de cassation upheld it: the payment was late. | « […] le virement ne vaut paiement que lorsqu'il a été effectivement réalisé par l'inscription de son montant au compte du bénéficiaire ; que la cour d'appel, qui a constaté que la somme due […] n'avait été inscrite que le 11 juin 1985 au crédit du compte […], en a justement déduit que le paiement était tardif et que l'intéressée était fondée à se prévaloir de la clause résolutoire […] » |
| [CA Angers, ch. A commerciale, 16 juin 2026, 21/01605](https://librejustice.fr/decision/r7d7KN_ePsWT) (as M3b-3 describes it; re-read) | A camping-car loan accepted 17 June 2017; a notice of 11 January 2019, ten days, not regularised; the acceleration by the letter of 7 February 2019; a repayment plan agreed and kept; a notice of 9 September 2019 claiming 3 595,79 € « sous quinzaine »; an action on 19 September 2019. The court held a tacit waiver of the 7 February acceleration and, the fifteen days not having expired on 19 September, no new acceleration acquired; it also dated the first unregularised incident (R312-35) on 5 July 2018 and resolved the contract on another ground. | « […] le délai de 15 jours qu'elle lui avait accordé pour régulariser le montant de l'impayé dans son courrier du 9 septembre 2019, reçu au vu de la signature de l'avis de réception, n'était pas expiré, de sorte que les conditions de l'acquisition d'une nouvelle déchéance du terme du prêt n'étaient pas réunies […] » |
| [CA Paris, pôle 4 ch. 9 A, 1er déc. 2022, 21/00556](https://librejustice.fr/decision/DLbCUrd0cfTB) (confirmation) | A personal loan of 14 190 € accepted 15 October 2011; unpaid instalments from June 2012; an avenant of 30 November 2012 rescheduling the whole sum then due over 106 months from 20 January 2013, before the acceleration of 28 August 2018; a second avenant of 21 October 2013. Applying L311-52 (the text R312-35 now carries), the court held the first avenant a réaménagement, the second without effect on the forclusion (« premier »), the borrower's payments of 1 263,21 € between 20 January and 21 October 2013 covering seven whole instalments (January to July 2013), so the first unregularised incident was the instalment of 15 August 2013; the action of 5 February 2020 was forclose and the judgment confirmed. | « Dans l'hypothèse où le prêt initial a fait l'objet de plusieurs réaménagements, seul le premier réaménagement ou rééchelonnement affecte le point de départ du délai de forclusion aux termes mêmes de l'article L. 311-52 du code de la consommation. » · « Ce second avenant, s'il procède à une nouvelle modification des modalités de remboursement du crédit, ne peut avoir d'effet interruptif au regard du calcul du délai de forclusion prévu à l'article L. 311-52 du code de la consommation lequel ne fait référence qu'au "premier" réaménagement conclu. » |
| [Cass. 1re civ. 1er oct. 2014, 13-21.327](https://librejustice.fr/decision/immzBWKKsSve) (inédit; rejet) | A credit of 8 000 € accepted 1 March 2008; after the borrowers' default the lender declared the acceleration by a letter of 27 July 2009; a conventional surendettement plan was established on 25 August 2009; the lender sued on 21 April 2011; the court of appeal held the action forclose. Rejet: a lender that relied on the acceleration, making its whole claim due, may no longer invoke a rescheduling under L311-37 al. 2 (the text R312-35 now carries). | « […] le prêteur qui s'est prévalu de la déchéance du terme et a de la sorte rendu exigible l'intégralité de sa créance, n'est plus fondé à invoquer un rééchelonnement du prêt au sens des dispositions de l'article L. 311-37, alinéa 2, du code de la consommation dans sa rédaction applicable en la cause […] » |
| [CA Paris, pôle 4 ch. 9 A, 26 oct. 2023, 21/17617](https://librejustice.fr/decision/wrzeMxHWf9sW) (infirmation) | Two consumer loans (25 000 € of 15 October 2015, 15 000 € of 28 June 2016) repaid by direct debits on the borrowers' current account; several instalments « impayée à bonne date » then regularised, some debited on an overdrawn account later back in credit; no debit after April 2019; the account settled by a transfer of 13 May 2020; the lender sued on 17 March 2021. The court held that payments are imputed on the oldest instalments, that a debit on an overdrawn account without an authorised overdraft does not artificially push back the forclusion's start unless the account later returns to credit, fixed the first unregularised incident in May 2019 and declared the action admissible; it held capitalisation excluded in consumer credit (L312-38). | « Il convient de rappeler que les règlements qui sont effectués s'imputent sur les échéances les plus anciennes et que s'il est exact qu'un prélèvement opéré sur un compte débiteur qui ne bénéficie pas d'une autorisation de découvert ne permet pas de repousser artificiellement le point de départ du délai de forclusion, il en va différemment lorsque le titulaire du compte régularise ensuite son découvert et que son compte bancaire repasse en position créditrice. » |
| [Cass. 2e civ. 8 juin 2023, 21-17.735](https://librejustice.fr/decision/LvEbNuVocG8S) (publié; cassation) | Three consumer credits with unregularised incidents in July and August 2014; the debtor applied to the surendettement commission on 12 November 2014, which on 15 January 2015 declared the application admissible and set recommended measures (a provisional 24-month plan); the debtor contested on 2 June 2016; by a judgment of 22 February 2018 the judge set a new plan; the debtor sued on 8 March 2019 for a declaration of forclusion; the court of appeal held that the commission's rescheduling before June 2016 had erased the July/August 2014 start. Cassation (L311-52 al. 2, L331-7): the commission's recommendation is not one of the text's events; the start moves to the first unregularised incident after the judge's decision giving the measures executory force. | « Il en résulte que la décision par laquelle la commission de surendettement recommande l'adoption de mesures de désendettement n'étant pas au nombre des événements visés à l'article L. 311-52 précité, le point de départ du délai de forclusion est reporté, dans ce cas, au premier incident de paiement non régularisé intervenu après la décision du juge conférant force exécutoire aux mesures. » |
| [CA Rennes, 2e ch., 26 janv. 2024, 21/03353](https://librejustice.fr/decision/vDnj6hV_Xcww) (infirmation; read 2026-12-13, review round 1) | A loan of 10 000 € accepted on 20 November 2009; the borrower applied to the surendettement commission in 2011, 2012, 2014 and 2017; conventional plans adopted on 30 June 2011 (after the first unregularised incident of August 2010), 26 June 2012, 18 December 2014 (after an incident of August 2014) and 3 May 2017 (after one of October 2016); the acceleration by registered letter on 3 August 2019, the action on 2 March 2020, held forclose by the tribunal judiciaire of Quimper. The court held the forclusion not acquired on 3 May 2017, « régulièrement interrompu par les plans conventionnels de surendettement antérieurement adoptés », dated the first unregularised incident after the last plan in July 2019 and declared the action admissible; it stated the rule that a rescheduling moves the start only if made before the forclusion expired. | « Dans tous les cas, le réaménagement ou le rééchelonnement de la dette ne peut reporter le point de départ du délai de forclusion que s'il est intervenu avant l'expiration de celui-ci. » |
| [CA Lyon, 1re ch. civ. A, 26 juin 2025, 23/07518](https://librejustice.fr/decision/cyE0cHlOWd7I) (renvoi after Cass. 2e civ. 8 juin 2023; infirmation; read 2026-12-13, review round 1) | The case of Cass. 2e civ. 8 juin 2023: three consumer credits of Cofidis, their first unregularised incidents in July 2014 (two) and August 2014; the commission's recommended measures of 15 January 2015 (a provisional 24-month plan pending the sale of the debtor's property), contested on 2 June 2016; by a judgment of 22 February 2018 the tribunal d'instance of Nantes set a new plan. The court held that the commission's recommendation was no rescheduling decision and did not interrupt the forclusion, which had run entirely before that judgment; it declared the lender's action forclose for the three loans and ordered it to repay the 8 857,23 € paid under the plan. | « […] la décision de la commission n'a pas interrompu le délai de forclusion qui a entièrement couru avant que le tribunal de Nantes statue, par jugement du 22 février 2018 […] » |
| [Cass. 1re civ. 9 févr. 2012, 11-14.605](https://librejustice.fr/decision/E8L98IEur4ny) (publié; cassation partielle sans renvoi) | A revolving credit of May 2001 increased without a new offer; after a notice, the bank closed the account, declared the acceleration and sued; the court of appeal ordered capitalisation (art. 1154). Partial cassation: L311-32 (old) bars capitalisation. | « […] fait obstacle à l'application de la capitalisation des intérêts prévue par le second texte susvisé ; » |
| [Cass. 1re civ. 19 juin 2013, 12-16.651](https://librejustice.fr/decision/2ZI-pqS0t9Xq) (publié; cassation) | A bridging home loan of 15 February 2005 computing contract interest on 360 days; the court of appeal held the stipulation free; cassation: for a consumer the contract rate is computed on the calendar year. | « […] le taux de l'intérêt conventionnel mentionné par écrit dans l'acte de prêt consenti à un consommateur ou un non-professionnel doit, comme le taux effectif global, sous peine de se voir substituer l'intérêt légal, être calculé sur la base de l'année civile ; » |

No text or Cour de cassation decision read decides four questions (two courts of appeal decide OQ-112's first, in its
default's direction: review round 1); each gets the conservative default (claims less), « à vérifier » on the card, a
founder question (§10) and an open question for counsel (COMPLIANCE §9):

- **OQ-112** — a restart (a first rescheduling, a plan or measures) dated after the forclusion was acquired, or on or
  after an acceleration the engine does not count (or on its very day): default, no restart (the earlier start is
  kept). Cass. 1re civ. 1er oct. 2014 (inédit) holds only that a lender that relied on the acceleration may not invoke a
  later rescheduling (a plan a month after it); Cass. 2e civ. 8 juin 2023 decides which surendettement decision moves
  the start, not whether a start moves once the forclusion is acquired. Two courts of appeal decide the first question
  in the default's direction (review round 1, LAW-5): CA Rennes 26 janv. 2024 states that a rescheduling moves the start
  « que s'il est intervenu avant l'expiration de celui-ci », and CA Lyon 26 juin 2025, the renvoi court after Cass. 2e
  civ. 8 juin 2023, held the forclusion run entirely before the judge's plan of 22 February 2018 and the action
  forclose. Courts of appeal, not the Cour de cassation: the question stays open for counsel, the default unchanged.
- **OQ-113** — « conclu entre les intéressés »: what makes a rescheduling (CA Paris 1er déc. 2022 defines a
  réaménagement as an agreement on the whole sum due, before any acceleration, the contract's main terms unchanged).
  Default: only a rescheduling recorded by ops with its signed agreement as the pièce counts (the form says so; the
  database already requires a document of the file for every fact ops record); a tape's never does.
- **OQ-115** — the date of a plan or measures: the plan's adoption, the commission's imposed measures, or the judge's
  decision giving recommended measures executory force — never the commission's recommendation (Cass. 2e civ. 8 juin
  2023). Default: ops record that date (the form says which); the file is hors calcul from it (L733-1, design D11), so
  the incident after it is not computed: the forclusion keeps the earlier start, « à vérifier ». *Superseded by §11
  (review rounds 1 and 2): the earlier start is kept when the table recorded is the contract's (or another in force
  before the measures) — review round 4: only when it is an incident read before them, else no date; when it is the
  one the measures put in place, the start before them cannot be read and no date is given (`forclusion_start_unread`,
  founder question 13 a).*
- **OQ-118** — an instalment paid by a payment later returned (a rejected debit, a transfer recalled): the instalment is
  read as never paid by it, its incident at its own due date (the earlier date). CA Paris 26 oct. 2023 holds that a
  debit on an overdrawn account does not « repousser artificiellement » the start unless the account later returns to
  credit; our records see the return, never the debtor's account: a payment we keep counts, one returned never did.

## 2. The packs

### 2.1 `worker/rule_packs/consumer_instalment_loan.consumer_credit_pre_ccd2/2016-10-01.r1.yaml`

Design §7.5, normalised as the M3a-2 fixture, with the references of §1 (`read_on: 2026-12-12`, `versions_read`):

- `applies_by: contract_date`, `transitional_ref: ord_2025_880_art_99`, `coverage: {contract_date_from: 2016-10-01,
  contract_date_before: 2026-11-20}` (new key, below): outside it, hors calcul `outside_coverage`.
- inputs: `contract_rate_percent` required; `rate_type` required, `allowed: [fixed]` (variable or actuarial: hors
  calcul, as the professional pack); `statutory_indemnity_clause` optional.
- conventions: D1/D2, `year: calendar`, `refuse_day_counts: [ACT/360, 30/360, 30E/360]` (Cass. 1re civ. 19 juin 2013).
- whitelist `[principal, contractual_interest, late_interest, statutory_indemnity, procedure_cost]` (L312-38).
- streams: `schedule_interest` (until a counted acceleration or an admissibility); `late` (`late_interest` on
  `[principal]` from the counted acceleration — its `requires` the notice with an expired delay, the M3b-3 readings —,
  at the contract rate (L312-39), stopped by an admissibility (L722-14) or an opening (L622-28)).
- charge `d312_16`: 8 % of the capital after the last instalment due at the acceleration (D312-16; OQ-5, OQ-61),
  `requires_term: statutory_indemnity_clause`, after a notice (1231-5 al. 5), unless accelerated before our servicing
  start, unless the seller already included it (`seller_included: statutory_indemnity`), unless an admissibility on or
  before the acceleration; `exclusive_group: d312`; `bears_interest: false`.
- `capitalisation: false` (Cass. 1re civ. 9 févr. 2012; the validator and the database refuse any other).
- allocation: interest first, `unclassified: held`, `not_yet_due_capital: held_until_acceleration`.
- limitation: one forclusion, `P2Y` (R312-35), `from: [first_unregularised_incident_computed,
  non_payment_after_termination]`, `restart_after: [rescheduling, surendettement_measures]`, `interrupted_by:
  [court_claim_filed]`, `ref` R312-35 (its three spans), 2220, 2241, 2242 and the four decisions of §5, `basis:
  [r312_35]`.
- hors calcul: surendettement measures (L733-1), interest forfeiture (L341-8 old), a judgment (1231-7), a judge's
  delay with a reduced rate or capital first (1343-5 al. 2), a variable rate (1343-1 al. 2).

### 2.2 `worker/rule_packs/consumer_instalment_loan.consumer_credit_ccd2/2026-11-20.r1.yaml`

A copy (OQ-10's default, design §7.5) with `coverage: {contract_date_from: 2026-11-20}`, `transitional_ref:
ord_2025_880_art_99` (I: « entre en vigueur le 20 novembre 2026 »), and the CCD2 texts: L312-38, L312-39, D312-16,
R312-35 read at 2026-11-20 and 2026-12-12 are unchanged (no CCD2 version on LibreJustice); the interest forfeiture
cites L341-4 in its version from 2026-11-20 (L341-8 is now the overdraft's). The same golden cases give the same
figures under both packs (§8).

A contract concluded **on** 20 November 2026: « en cours au 20 novembre 2026 » (art. 99 II) could read either way;
boarding assigns CCD2 from that day (`claim_types.v1.yaml` `ccd2_from: 2026-11-20`, `>=`). The two packs compute the
same figures, so nothing turns on it today: OQ-10 is updated (counsel), no new question.

`make rule-packs` writes one migration per pack (`<ts>_rule_pack_consumer_instalment_loan_*`).

## 3. Validators, each with its named error and a failing fixture (`invalid_cases.yaml`), before the packs

| Rule | Error | Fixture (base `consumer`) |
|---|---|---|
| R312-35's two restarts exactly: the first rescheduling and a plan or measures; a court claim interrupts (2241), never restarts | `forclusion_restart` | `r11_consumer_forclusion_court_claim_restart`, `r11_consumer_forclusion_one_restart` |
| R312-35's two anchors exactly (the first unregularised incident, the non-payment after termination) | `forclusion_anchors` (new) | `r11_consumer_forclusion_one_anchor`, `r11_consumer_forclusion_three_anchors` |
| the consumer forclusion is R312-35's two years, citing it | `statutory_constant` | `r07_consumer_forclusion_five_years`, `r07_consumer_forclusion_without_r312_35` |
| the regime's contract-date cut (ord. 2025-880 art. 99): pre-CCD2 contracts before 2026-11-20 only; CCD2 from 2026-11-20 | `ccd2_cut_off` (new) | `r14_consumer_pre_without_cut`, `r14_consumer_ccd2_before_cut` |
| a charge's seller skip names its own component; D312-16 has it | `seller_skip` (new) | `r06_consumer_d312_16_skip_other`, `r06_consumer_d312_16_without_skip` |
| (pins, existing) the whitelist, capitalisation false, the acceleration's notice, the admissibility stop, the capital held, 360-day bases refused, D312-16's 8 % at the acceleration | existing codes | existing fixtures, re-run on the consumer base |

`FORCLUSION_RESTARTS` loses `court_claim_filed` for every pack (a restart is R312-35's; the court claim is an
interruption, `interrupted_by`).

## 4. The schema

`coverage.contract_date_before` (exclusive, ISO date): `rules.hors_calcul` adds `outside_coverage` from our start for a
contract on or after it. Not in `compute_sha256`'s exclusions (it computes).

## 5. Engine

### 5.1 The forclusion (R312-35; `limitation.dates` gains a forclusion callback the replay supplies)

The schedule read is the loan's schedule in force — its latest version, imported or rebuilt (M3b-3) — and only inside
its window: from the last recorded rescheduling or measures dated before its first due date (the replacement that put
it in place), to the first one dated on or after its first due date (its replacement), exclusive: **a replaced schedule
is never read past its replacement** (and a replacement never before it). Recorded = ops' or the client's facts with
their document, live; **tape events are never read** (brief B8). *Superseded by §11 (review round 6): the window runs
from the last replacement dated on or before the first due date — a table whose first instalment falls on its
replacement's day is the one it put in place (a table replaced on its own first day was never in force), its first
instalment an incident after it — to the first dated after it. Superseded in turn (review round 7, founder question 19):
that premise is false for a contract's table, in force before its first instalment; a replacement dated on the table's
first due date is read both ways — from the one before it to it (replaced on its first day: the figures' reading) and
from it to the next (put in place by it) —, a forclusion date given only when both readings give it. Review round 8:
only for an imported table (an import names no agreement); a table rebuilt from the contract's own terms is the
contract's, replaced by the first recorded replacement whatever its day; a replacement the tape alone reports by the
table's first due date leaves the start before it unread (review round 9: one on a recorded replacement's day and of its
kind is that agreement, not the tape's alone); a reading cut before through
without an incident (the table replaced, hors calcul, servicing ended) is unread, never « no incident ».*

1. **The first unregularised incident at a day T** (`_incident_at`): always a schedule due date, never a cash date. The
   arrears at the end of T (the capital due by the schedule unpaid, the contract interest échu and the seller's declared
   interest unpaid) are imputed on the oldest instalments (CA Paris 26 oct. 2023 « […] les règlements qui sont effectués
   s'imputent sur les échéances les plus anciennes […] »; CA Paris 1er déc. 2022 counting whole instalments paid): the
   incident is the due date of the oldest instalment (capital + interest) the arrears still cover, walking back from the
   last due on or before T. **A payment later returned never paid its instalment** (OQ-118): until its return date its
   allocation is added back to the arrears. Arrears beyond the window's instalments: the window's first due date (the
   earliest our records allow). An instalment due on T counts (**an incident on the through day counts**). T is never
   before our servicing start, after the file's hors-calcul or servicing-end date, nor past the schedule's window; the
   base incident is read the day before the loan's first acceleration.
   **The opening estimate** is this walk-back landing before our servicing start (the seller's payments, imputed oldest
   first, through the opening); it never reaches before a restart: a restart that precedes our start bounds the window
   — the brief's « used only when no restart precedes our start », read so that the date stays the earliest our records
   support. *Superseded by §11 (review round 5): a restart on or before our start whose own table is not read gives no
   date unless the contract is at most two years old at it — no day of ours precedes it, and the opening, after the
   restart, read on the table it replaced is no reading of the days before it (4 700,00 − 4 670,71 € gave #27 on the
   contract's table, where nothing paid from 2023 had the forclusion acquired on 2025-04-05): the estimate is used only
   when no restart precedes our start, as the brief says. Superseded by §17 (M3b-3's final head): what our opening owes is
   read both ways, by component and as one sum, the earlier date kept, and an instalment since our start counts for what the
   run booked of it.*
2. **The start**: the earlier of the incident and the non-payment after termination (the loan's first acceleration,
   any source: its date makes the forclusion earlier, never later).
3. **Restarts, in date order** — the **first** recorded rescheduling of the loan (CA Paris 1er déc. 2022; a second
   never restarts) and each recorded plan or measures decision (`surendettement_measures`, OQ-115) — **only those dated
   before the loan's first acceleration** (Cass. 1re civ. 1er oct. 2014; any acceleration, tape included: it only ever
   stops a restart), each:
   - **acquired before it** (the running start plus two years before the restart's date, at any day our records
     cover): **stop** — no later restart applies (OQ-112, conservative), note `forclusion_restart_after_acquired`;
   - else the start becomes the incident after it (and any acceleration after it), read on the schedule that restart
     put in place; when the schedule in force is not that one (it starts on or before the restart, or the file is hors
     calcul from the restart — measures are), the restart cannot be read: **the earlier start is kept** (claims less),
     note `forclusion_restart_unread` (« à vérifier »). *Superseded by §11 (review rounds 1 and 2): the days before a
     restart are read on the table in force then; when that is not the one recorded (the restart's own table imported,
     before our start too), no date is given (`forclusion_start_unread`, founder question 13 a) unless the contract is
     at most two years old at the restart; when the table recorded is the one in force before the restart, a recorded
     court claim that interrupted the running period before its uninterrupted last day, the restart coming after that
     day, makes its acquisition unknown (C. civ. 2242, 2243): the earlier start kept
     (`forclusion_restart_during_instance`, founder question 17 a); on the restart's own table, no date whatever the
     claim; without any schedule, no date (review round 3). Review round 4: « the earlier start is kept (claims less) »
     holds only when that start is an incident read before the restart; when none is read before it, the start would
     be the acceleration, dated after the restart and possibly later than the unread first incident after it (claims
     more): no date (`forclusion_restart_unread` `<kind>:<cause>:none`).*
   A restart after the first acceleration: note `forclusion_restart_after_acceleration`; a second rescheduling:
   `forclusion_second_rescheduling`; each without effect.
4. **Interruption**: a recorded court claim inside the running period starts a new one from its date (C. civ. 2241;
   the period's end is a lower bound while the instance lasts, 2242; as today). Acknowledgements: never (2220; the
   validator refuses them).
5. Prescription lines keep their behaviour (the latest restart; brief « prescriptions keep the latest date »); the
   professional loan's prescription reads the same first-incident anchor (one definition of the vocabulary's anchor).

### 5.2 `notice_delay_not_assessed` (Cass. 1re civ. 29 mai 2024; OQ-61)

For the consumer regimes (`packs.DELAY_NOT_ASSESSED_REGIMES`, the regimes whose borrower is a consumer: the decision
applies the unfair-terms rule of consumer contracts), each acceleration **the run counts** gets a note with the notice's
delay in days: the engine never judges whether the delay was « raisonnable ». Never written where nothing is computed
from it: hors calcul by then, after the servicing end, an item outside coverage, a probe replay. The card shows it only
while the same summary counts that acceleration (no `acceleration_*` reason for the loan, the file not hors calcul, the
note dated on or before `as_of`): **a stale note is hidden**.

### 5.3 D312-16

The base is the capital remaining due after the last instalment due at the acceleration — the lower of the schedule's
CRD after it and the loan's principal then (a prepayment lowers it). **A base of zero or less: no line** (note
`indemnity_base_nil`). The seller skip names `statutory_indemnity` itself (validator `seller_skip`); its note on the
card names the D312-16 indemnity, not the B2B €40 (B6). A clause recorded « non »: `term_false`, worded « enregistrée «
non » » (B6), apart from `term_missing`.

### 5.4 Capitalisation

Forced false: the validator (§7.6 rule 5), the database (LG009, pgTAP 052) and a property (no capitalisation line for a
consumer pack whatever the clause or the dates; oracle lists keep duplicates).

## 6. The summary, the card and the fact form (French; B6, B7)

- Notes worded in `card.ts`: `notice_delay_not_assessed` (« Déchéance du terme retenue après une mise en demeure
  laissant N jours : le calcul n'apprécie pas si ce délai est raisonnable (Cass. 1re civ. 29 mai 2024), à vérifier
  (question ouverte OQ-61). »), `forclusion_restart_unread`, `forclusion_restart_after_acquired`,
  `forclusion_restart_after_acceleration`, `forclusion_second_rescheduling`, `indemnity_base_nil`; `seller_included`,
  `barred`, `term_false` / `term_missing` worded per component (the D312-16 indemnity, the €40). Each sentence once
  (`cardLines`); the wiring test covers every new code.
- Fact form on a consumer pack (OQ-113, OQ-115): « Rééchelonnement » is « Réaménagement ou rééchelonnement conclu entre
  les intéressés », its date « Date de conclusion de l'avenant », its pièce « Avenant signé (pièce du dossier) »
  (required, as every fact's), its effect: only the first, before any déchéance du terme, moves the forclusion's start
  to the first unregularised incident after it (R312-35; OQ-112, OQ-113); measures: « Date à laquelle les mesures
  s'imposent (plan adopté, mesures imposées, ou décision du juge leur conférant force exécutoire) » (OQ-115).

## 7. Database

The two generated pack migrations; no hand-written migration then (two since: §12, §13; the consumer packs already read pending money and their
loans' schedules: M3b-3's `private.pack_reads_pending`; the whitelist rows for both consumer regimes and the
capitalisation refusal exist since M3a-3). pgTAP `056_consumer_loan.test.sql`: the two versions loaded, inactive, TO
VALIDATE (no validation row), by contract date; `private.pack_reads_pending` true for both; the whitelist of both
consumer regimes and LG010 on another component for `consumer_credit_ccd2`; LG009 on a capitalisation of a CCD2 file;
the card's `pack.limitation` for a consumer file (one forclusion, `interrupted_by` the court claim only, its basis
R312-35).

## 8. Tests first (each seen failing for its reason)

- Validators: §3's fixtures. `test_consumer_pack`: both packs load, the migrations unchanged, every quote a span of §1,
  read on 2026-12-12, TO VALIDATE, the two packs computing alike (`compute_view` equal but for `coverage`), the golden
  cases on them.
- Golden `consumer_instalment_loan/pack-*` on the committed packs: `pack-example-1.d1` (4 658,15 €) and
  `pack-example-1.as-written` (4 658,85 €); `pack-cutoff-pre` (contract 2026-11-19, pre-CCD2) and `pack-cutoff-ccd2`
  (2026-11-20, CCD2) — the same figures, the notice's delay 45 days —, `pack-cutoff-pre-on-ccd2-date` and
  `pack-cutoff-ccd2-before` (outside coverage); `pack-notice-365` (365 days); `pack-no-acceleration-notice` (nothing added);
  `pack-before-cutoff` (no indemnity); `pack-seller-included`; `pack-clause-false`, `pack-clause-absent`;
  `pack-d312-16-base-nil`; forclusion: `pack-forclusion-second-rescheduling` (the first restarts, the second does not),
  `pack-forclusion-plan-after-acceleration`, `pack-forclusion-acquired`, `pack-forclusion-returned-payment`,
  `pack-forclusion-through-day`, `pack-forclusion-opening-estimate`, `pack-forclusion-restart-before-start`,
  `pack-forclusion-replaced-schedule`, `pack-forclusion-oldest-first`; `pack-capitalisation-clause` (a clause recorded:
  nothing capitalised).
- Properties (Hypothesis; oracles are lists, duplicates kept): no capitalisation for a consumer pack; only whitelisted
  components; the incident is a schedule due date; the walk-back equals a brute-force oldest-first imputation; a
  restart never moves the start earlier than the incident it replaces except to keep it (OQ-112).
- pgTAP §7; DB path (example 1 boarded as a consumer file, its terms, notice and acceleration recorded: =
  `pack-example-1.d1`; a CCD2 file of 2026-11-20); summary rows (the card fixture gains the consumer cases); vitest
  (card copy, the stale note hidden, the fact form's consumer copy); E2E `file-calculation-consumer-loan.spec.ts`
  desktop + mobile; screenshots `m3-consumer-loan-file-*`.

## 9. Timed paths

The nightly summary (every loan file's replay now computes the forclusion's start: a walk-back per evaluation day,
bounded by the schedule): the 50k nightly (≤ 300 s) is re-run on loan files. No trigger, read or table changes: the
statement import and allocation are untouched (not re-timed). CI's `scale` job is dispatched before merge (the engine
path).

## 10. Founder questions (each default is built; answer « 1 ok, 2 b … »)

1. **Coverage**: the pre-CCD2 pack for contracts from 2016-10-01 to 2026-11-19, the CCD2 pack from 2026-11-20 (ord.
   2025-880 art. 99); earlier contracts hors calcul (ord. 2016-131 art. 9: the old civil code). Default ok.
2. **The CCD2 pack is a copy** of the pre-CCD2 one, citing L341-4 for the interest forfeiture (OQ-10). Default ok.
3. **Late interest** after a counted acceleration only, at the contract rate, on the capital (L312-39; OQ-4, OQ-62).
   Default ok.
4. **D312-16**: 8 % of the capital after the last instalment due at the acceleration, the lower of the schedule's and
   the principal then; none on a base of zero; once, after a notice; never if accelerated before our start or included
   by the seller (OQ-5, OQ-61). Default ok.
5. **The acceleration** as on professional loans (M3b-3's readings, a notice with an expired delay). Default ok.
6. **The notice's delay is not judged** (Cass. 1re civ. 29 mai 2024): the card says « à vérifier » with the delay.
   (b) block an acceleration on a delay under N days. Default a.
7. **The first unregularised incident** imputes payments on the oldest instalments (CA Paris 2022, 2023). Default ok.
8. **A returned payment never paid its instalment** (OQ-118): the incident at the instalment's due date. Default ok.
9. **Restarts**: the first rescheduling and each plan or measures decision, before the first acceleration; after the
   forclusion is acquired, none (OQ-112). Default ok.
10. **A rescheduling counts only recorded by ops with the signed agreement** (OQ-113). Default ok.
11. **Measures' date**: the adoption or the judge's decision giving them force, never the commission's recommendation
    (OQ-115). Default ok.
12. **A restart whose schedule is not recorded** (or after which the file is hors calcul): the earlier start kept, « à
    vérifier ». (b) no forclusion date at all. Default a. (Review round 4: the premise holds only when the earlier
    start is an incident read before the restart — the first incident after it is later, so keeping it claims less;
    when no incident is read before it, the earlier start would be the acceleration, after the restart, which may be
    later than that first incident: no date then, as in b. Review round 5: the incident must be one our data date
    before the restart — for a restart on or before our start, only when the contract is at most two years old at it;
    otherwise the « incident » would be the opening, after the restart, read on the table it replaced: no date, as in
    b. And the loan's figures stop at the restart while its table is not imported: provisional.)
13. (review round 1, LAW-3) **The start before a restart cannot be read** (the table in force then is not the one
    recorded — the restart's own table imported, or a later one —, or it was replaced, or the file hors calcul): no
    forclusion date, the card says why, « à vérifier ». (b) read each imported version and the table the contract's
    terms rebuild (the replay's figures would then follow each version: a later slice). Default a. (Review round 2: a
    restart before our start whose own table is the one recorded too, unless the contract is at most two years old at
    it. Review round 3: a loan without any schedule — none imported, none the terms rebuild — too, whatever its
    restarts: note `forclusion_start_unread` `schedule_missing`, never the acceleration's date. Review round 5: a
    restart on or before our start whose own table is not read too, the contract more than two years old at it —
    `before_start` —, and a line that is not a loan — `not_a_loan`.)
14. (review round 1, ENG-4; OQ-120) **A rescheduling known from the tape only** restarts nothing and makes a later one
    ops record the second (no restart either). (b) the recorded one restarts. Default a.
15. (review round 1, LAW-6; OQ-119) **CPC 642 al. 2 is not applied** to the forclusion: a restart the Monday after a
    Sunday last day comes after it is acquired (TJ Poitiers 13 janv. 2026; Cass. 2e civ. 7 avril 2016 for a
    prescription). (b) prorogue to the next working day. Default a.
16. (review round 1, ENG-1) **After a restart before our start**, the first unregularised incident is read on the table
    it put in place from the restart (the opening estimate, the earlier date our records support). (b) the brief's
    literal rule: only from our start (a later date). Default a. (Review round 2: only once question 13 a lets it be
    read — the contract at most two years old at the restart; otherwise no date.)
17. (review round 2, LAW-2) **A restart after the forclusion's uninterrupted last day, a recorded court claim having
    interrupted it**: « L'interruption résultant de la demande en justice produit ses effets jusqu'à l'extinction de
    l'instance. » (C. civ. 2242) and « L'interruption est non avenue si le demandeur se désiste de sa demande ou laisse
    périmer l'instance, ou si sa demande est définitivement rejetée. » (2243); no event records the instance's end or
    outcome, so whether the forclusion was acquired before the restart is not known: never « acquired »; the earlier
    start kept, « à vérifier » (note `forclusion_restart_during_instance`). (b) read the instance as still running: the
    restart applies (a later start). Default a.
18. (review round 6, new:same-day-imported-table-read-as-replaced; **superseded by 19**, review round 7) **A table
    whose first instalment falls on its rescheduling's day** was read as the one the rescheduling put in place, on the
    premise that « a table replaced on its own first day was never in force » — false for a contract's table, in force
    from the contract's date weeks before its first instalment (the reviewer's file: the contract's own table recorded,
    a rescheduling on its first due date read as having put it in place, 126,01 € of interest and a forclusion date «
    lu sur le tableau d'amortissement qu'il met en place », none of it known). Were the table known to be the
    agreement's, its first instalment, unpaid, would still be the first incident after it (R312-35 al. 2 « […]
    intervenu après le premier aménagement ou rééchelonnement […] »; the earlier start, claims less, OQ-113).
19. (review round 7, new:contract-table-replaced-on-its-first-due-date-read-as-put-in-place) **A recorded table whose
    first instalment falls on a replacement's day** (a rescheduling, or measures) may be the one it put in place or the
    one it replaced on its first day, and no record says which (`import_schedule` names no agreement): both readings are
    made — the figures read it as replaced (claims less: nothing more computed from that day but the imputation of
    payments on what was due the day before, the capital not yet due on its eve held), the file provisional with the
    date conflict named (`schedule_same_day_replacement`, never « est à importer »); a forclusion date only when
    both readings give it (none as they stand: note `forclusion_start_unread` `<kind>:same_day`, « à vérifier »); the
    professional loan's prescription reads it as replaced, as the figures do: no date (question 39 of the stack; the
    earliest incident either reading dated, until M3b-3's final head). (b) let ops say which agreement
    an imported table belongs to (`import_schedule` records it, the form asks; a later slice), the figures and the
    forclusion then following that reading. Default a. (Review round 8: a table rebuilt from the contract's own terms —
    none imported — is known to be the contract's: read as replaced by the first recorded replacement whatever its day,
    `schedule_replaced`; and before our start an imported table's first instalment bounds nothing, the two years running
    from the contract's date, `contract_before_start`. Fix round 3 on the stack: a replacement recorded since the table was
    imported replaced it, its own or not, whatever the first due date: the table is asked for again.)
20. (review round 8, new:professional-prescription-start-from-a-cut-reading; OQ-121) **A start our records stop reading
    before it**: when the reading of the first unpaid instalment stops before it reads one — a table replaced by a
    rescheduling whose own table is not imported, the file hors calcul, our servicing ended —, an instalment may fall
    unpaid after the cut, before the acceleration: no date — the professional loan's prescription and the consumer
    loan's forclusion alike —, never the acceleration's in its place (a later start, claims more), unless an incident is
    read on or before the earliest day an unread one could fall on, or the acceleration comes on or before that day;
    « à vérifier » (note `forclusion_incident_unread`). (b) the acceleration's date, « à vérifier ». Default a.
21. (review round 8, new:first-instalment-bound-trusts-a-table-after-a-tape-rescheduling; OQ-120) **A table after a
    replacement the tape alone reports**: a rescheduling (or measures) the seller's tape reports, after the latest
    recorded replacement before the recorded table's first due date and on or before that day, may have put that table
    in place; under question 14's default (the tape restarts nothing) the table in force before it, not recorded, may
    hold the first incident: no forclusion date, the note naming the tape's fact, « à vérifier ». (b) read the recorded
    table as the contract's (the tape fact ignored, brief B8). Default a.

New open questions for COMPLIANCE §9: **OQ-112**, **OQ-113**, **OQ-115**, **OQ-118** (§1); review round 1: **OQ-119**
(CPC 642 al. 2), **OQ-120** (a rescheduling from the tape). Review round 2: question 13 now also covers a restart before
our start; question 17 is a data gap (the instance's end), recorded on OQ-112's default, no new open question. Review
round 6: question 18 is recorded on OQ-113's default, no new open question. Review round 7: question 19 (a data gap:
which agreement a table belongs to) supersedes 18, recorded on OQ-113's default, no new open question. Review round 8:
**OQ-121** (question 20, a start our records stop reading before it); question 21 recorded on OQ-120's default.

## 11. As built (2026-12-13)

What the build changed from this plan, each in ADR-0015 « Consumer instalment loan (M3b-4) »:

- **Case names** (§8): `pack-no-notice` is `pack-no-acceleration-notice` (the B2C card fixture already has a
  `pack-no-notice`); the first rescheduling's restart and the second's none are one case,
  `pack-forclusion-second-rescheduling`; `pack-forclusion-acquired-stops` is `pack-forclusion-acquired`.
- **The walk-back** (§5.1): the first unregularised incident imputes the arrears on the oldest instalments (CA Paris
  2022, 2023) for every pack that names `first_unregularised_incident_computed`, the professional loan's prescription
  too (M3a-4 stopped at the last day the arrears were nil); M3b-3's golden cases are unchanged.
- **A restart read on the schedule it put in place** (§5.1): the replay loads one schedule per loan (the latest
  version); a restart whose following incident falls outside that schedule's days, or after which the file is hors
  calcul (measures always are), keeps the earlier start with `forclusion_restart_unread` (founder question 12 a; review
  round 4: only when it is an incident read before the restart, else no date).
  Whether the forclusion was acquired before a restart is read on the days our records cover only; acquired once the
  incident still runs at the end of its last day (« Tout délai expire le dernier jour à vingt-quatre heures. », CPC 642
  al. 1, read 2026-12-13): a restart on the last day counts, one the next day does not.
- **Validators** (§3): `forclusion_restart` refuses a court claim as a restart for every pack (it interrupts:
  `interrupted_by`); `seller_skip` fires only where no other error says it; the schema gains
  `coverage.contract_date_before` and `limitation[].open_questions` (§4).
- **D312-16's base** (§5.3): the lower of the schedule's capital after the last instalment due and the principal
  then, also on the M3a-2 consumer fixture (which now declares its coverage, 2016-10-10 to 2026-11-19).
- **The delay note** (§6) is written for every consumer-credit regime whose run counts the acceleration
  (`DELAY_NOT_ASSESSED_REGIMES`).
- **Migrations** `20261213090000` (CCD2) and `20261213090100` (pre-CCD2), generated by `make rule-packs` and dated
  after the M3b-3 branch's own.
- **Two M3a-4 engine tests** changed with the rules: a 2015 contract under the consumer fixture is now hors calcul
  (`outside_coverage`), and a rescheduling whose schedule is not recorded leaves the start at the first incident before
  it, with its note.
- **Review round 1** (2026-12-13; ADR-0015 « M3b-4 « consumer instalment loan » review round 1 », one line per finding):
  - **The packs** (r1, unmerged, fixed in place and their migrations regenerated): Cass. 1re civ. 29 mai 2024 and ord.
    2016-131 art. 9 described as they read; CA Rennes 26 janv. 2024 and CA Lyon 26 juin 2025 cited on the forclusion
    (§1, OQ-112); L733-1 read in its 2016-2017 version too. Thirty-five references (thirty-three read on 2026-12-12,
    the two decisions and L733-1's earlier version on 2026-12-13).
  - **Validators** (§3): `forclusion_required`, `consumer_hors_calcul`; `statutory_indemnity_amount` (the clause),
    `indemnity_frequency` (never before our start), `ccd2_cut_off` (the pre-CCD2 pack from 2016-10-01) extended.
  - **The forclusion** (§5.1): the walk-back reads a payment from its own date (a bank payment's booking date; a
    payment before our start never on our start) and always reaches before our start, bounded by the restart that put
    the table in place (§5.1's « earliest our records support », not the brief's « only when no restart precedes our
    start »: founder question 16); whether it was acquired before a restart counts the recorded court claims and is
    never read as « no incident » on days the recorded table cannot say — no date then (founder question 13), unless the
    contract is less than two years old; a reading after a restart cut by the file's hors calcul or the table's
    replacement without an incident is unread; a rescheduling the tape reports makes a later recorded one the second
    (founder question 14); CPC 642 al. 2 set aside (founder question 15).
  - **Notes and card**: the acceleration's date and state on `forclusion_restart_after_acceleration` (never «
    postérieur » on its day), the cause and `kept`/`none` on `forclusion_restart_unread`, new `forclusion_start_unread`,
    `forclusion_tape_fact`, `forclusion_returned_payment`, `indemnity_rounds_to_nil`; the delay note reads the counted
    acceleration's own notice; the fact form's R312-35 words on consumer packs only; the rescheduling's effect says the
    table must be imported.
- **Review round 2** (2026-12-13; ADR-0015 « M3b-4 « consumer instalment loan » review round 2 », one line per finding):
  - **A court claim's instance** (LAW-2; founder question 17): C. civ. 2242 and 2243 read on LibreJustice (version from
    2008-06-19, read 2026-12-13). Whether the forclusion was acquired before a restart is decided on its uninterrupted
    last day; when a recorded court claim interrupted the running period, our records cannot say (the instance may run,
    have ended, or the interruption be void), so the engine never calls it acquired: the earlier start is kept and the
    note `forclusion_restart_during_instance` names the claim and the uninterrupted last day (`limitation.interruptions`
    gives the claims `interrupted_end` counts). A claim on the incident's own day counts, a tape's never does.
  - **A restart before our start** whose own table is the one recorded: the days before it are on the contract's table,
    not recorded, so founder question 13 a applies — no date (`forclusion_start_unread`) — unless the contract is at
    most two years old at the restart (then `forclusion_restart_before_start`, its detail the contract's date). Golden
    `pack-forclusion-restart-before-start` now gives no date; `pack-forclusion-restart-before-start-recent` the start.
  - **A returned payment's note** is dated at the instalment it was imputed on (oldest first, the payments counted by the
    reading day in the order of the days they paid), its last instalment in the detail when it reached several (golden
    `pack-forclusion-two-returned-payments`).
  - **Validators**: `consumer_hors_calcul` refuses a measures cause with a `kind` or `any` (fixture
    `r03_consumer_measures_only_with_a_flag`); new `forclusion_interruption`, the consumer forclusion interrupted by a
    court claim (fixtures `r11_consumer_forclusion_not_interrupted`, `r11_consumer_forclusion_interruption_missing`).
  - **Card**: OQ-119 named for a last day on a Saturday, a Sunday or a holiday (C. trav. L3133-1, and L3134-13's Good
    Friday and 26 December, read 2026-12-13); measures named as measures after an acquired forclusion; COMPLIANCE
    OQ-115's default states both outcomes, §1 and §5.1 above marked superseded.
  - **Tests** killing the reviewer's surviving mutants (14 engine, 3 card) and each fix's own mutants.
- **Review round 3** (2026-12-13; ADR-0015 « M3b-4 « consumer instalment loan » review round 3 », one line per finding):
  - **No schedule, no date** (founder question 13 a): a loan without any schedule (none imported, none the terms
    rebuild) gives no forclusion date, whatever its restarts — never the acceleration's — and one start note,
    `forclusion_start_unread` with `schedule_missing` (the restarts' notes that read no table — the tape's, a second
    rescheduling, one after the acceleration — still written: review round 4); `forclusion_restart_before_start` is
    written only once the restart's own table was read (golden `pack-forclusion-schedule-missing`).
  - **OQ-115's court-claim sentence**: a recorded court claim keeps the earlier start only when the table recorded is the
    one in force before the measures and they come after the forclusion's uninterrupted last day; on the measures' own
    table no date is given whatever the claim (COMPLIANCE OQ-115, INT-14, CALCULATION_RULES, §5.1's superseded note).
  - **Tests** killing the reviewer's seven surviving mutants (six engine, one validator: fixture
    `r03_consumer_measures_only_of_a_kind`) and the fixes' own.
- **Review round 4** (2026-12-14; ADR-0015 « M3b-4 « consumer instalment loan » review round 4 », one line per finding):
  - **An unread restart keeps only an incident read before it** (founder question 12's premise): with no incident read
    before a restart whose table is not recorded (or after which the file is hors calcul), the earlier start was the
    acceleration, after the restart: no date now (`forclusion_restart_unread` `<kind>:<cause>:none`; golden
    `pack-forclusion-restart-unread-no-incident`, in the card's fixture); the rescheduling's effect on the fact form
    says the date keeps only an incident before it. §5.1 step 3 and question 12 corrected.
  - **OQ-115**: a recorded court claim matters only after the forclusion's uninterrupted last day — there it changes
    whether the forclusion is called acquired (the note), never the start (review round 5) —, and interrupts the date
    whenever one is given (C. civ. 2241).
  - **The schedule-missing note** names the table in force and what the contract's rebuild needs (a file's only loan,
    monthly, no deferral, the capital lent, the rate, the term and the first due date).
  - **Tests** killing the reviewer's survivors O1 (the restarts' notes that read no table, written without a schedule:
    the code kept, the « one note » of §11 and the benchmarks corrected) and O15 (a restart on our start's day is not
    before it); PROGRESS's note count (nine).
- **Review round 5** (2026-12-14; ADR-0015 « M3b-4 « consumer instalment loan » review round 5 », one line per finding):
  - **A restart on or before our start whose own table is not read** (§5.1 step 1, founder questions 12 and 13): no
    date unless the contract is at most two years old at it (`_acquired` → `before_start`; note
    `forclusion_start_unread` `<kind>:before_start:<the contract's date>`; golden
    `pack-forclusion-restart-before-start-unread`). The opening estimate is used only when no restart precedes our
    start, as the brief says.
  - **The figures after a replacement not recorded** (`replay._replaced`): a loan's recorded table replaced by a
    recorded rescheduling (or measures) whose own table is not recorded is never read past it for the figures either —
    nothing more of the loan is computed from that day (its schedule's interest, late interest, charges, capitalisation,
    its accelerations not judged, no capital not yet due held), the file provisional (`schedule_replaced`, since the
    replacement, its kind), on every loan pack; measures make the file hors calcul anyway. Golden
    `pack-schedule-replaced`; six forclusion cases' notes follow (no capital not yet due noted after the replacement, an
    acceleration on or after it not counted). The fact form's rescheduling effect says so on both loan packs.
  - **A line that is not a loan** (a judgment head, an instalment line without a table of its own) gets no forclusion
    date and its own note (`not_a_loan`), never the schedule-missing remedy it cannot take.
  - **Words**: a court claim never changes the start (it changes only the note: whether the forclusion is called
    acquired before the restart), and interrupts any date given (COMPLIANCE OQ-115); the rescheduling's effect says
    « le premier incident non régularisé que nos données datent avant lui ».
  - **Tests** killing the reviewer's survivors V2, V3, V9 and V11 (V7's line now holds only consecutive restarts:
    equivalent there, its case killed as M1); PROGRESS's golden counts marked as at the build, this round's given with
    their commands.
- **Review round 6** (2026-12-20; ADR-0015 « M3b-4 « consumer instalment loan » review round 6 », one line per finding):
  - **A payment after a replacement not imported** (`replay._not_yet_due`, `_held_notes`): review round 5 held no
    capital from the replacement (« none held: every payment imputes »), so a payment took capital not yet due, against
    the packs' `not_yet_due_capital: held_until_acceleration`, design §8.6 step 1 and the prepayment property (red on
    some draws). The replaced table is now read on its eve only: the capital not yet due then stays held (no payment
    imputes it while the table in force is not imported; an acceleration after the replacement is never judged), so a
    payment takes only what was due before the replacement and the rest is held. The note `not_yet_due_capital` dated
    on the replacement, `<amount>:<kind>` (« dont capital non échu la veille du réaménagement ou rééchelonnement du
    […] : retenu, aucun paiement ne l'impute tant que le tableau d'amortissement qu'il met en place n'est pas
    importé »); the reason and the fact form's effect say « rien n'est plus calculé du prêt à partir de cette date,
    sinon l'imputation des paiements sur ce qui était échu la veille ». Golden `pack-schedule-replaced-payment` (1 000,00
    € on 2025-10-10: 21,23 € of interest, 213,62 € of capital, 765,15 € held); seven cases' notes follow (the capital
    held after the replacement, each checked by hand against the table).
  - **A table whose first due date is its rescheduling's day** (`replay._window`; founder question 18): read as the one
    it put in place, never « n'est pas importé »; the forclusion's walk reads every instalment of that table, its first
    too (`_walk`, `_last_reached`: on or after the restart). Golden `pack-forclusion-same-day-table` (4 246,66 € over 24
    months from 2025-10-20: interest 97,78 €, forclusion 2025-10-20 → 2027-10-20).
  - **A later restart before our start** (`_acquired`, `_unread_detail`): after a first restart read on its own table,
    the two years run from it — `incident_before_start` at most two years after it (the forclusion cannot have been
    acquired, only the incident after it is unread), `before_start` with that restart's date and kind beyond; the card
    words both from that restart, never the contract's age.
  - **Tests** killing the reviewer's survivors O4 (the case above) and K1 (the plural with a contract date); O9
    equivalent on reachable data (`_replaced` iterating the items: only a line frozen by coverage with a table of its
    own, which `import_schedule` never gives); a guard that every `_Unread` cause is worded on the card.
- **Review round 7** (2026-12-20; ADR-0015 « M3b-4 « consumer instalment loan » review round 7 », one line per finding):
  - **A replacement on the recorded table's first due date, read both ways** (`replay._window` in `_reading`, `_same_day`,
    `_reading`; founder question 19, superseding 18): round 6 read it as the agreement that put the table in place, so
    a contract's own table, replaced on its first due date by a rescheduling whose table is not imported, was read in
    full (« Calcul à jour », 126,01 € of interest, 4 372,67 €, a forclusion date « lu sur le tableau d'amortissement
    qu'il met en place »). Both readings now: the figures read it as replaced (no interest from that day, the capital
    not yet due on its eve held, provisional `schedule_same_day_replacement`, the date conflict named), the forclusion
    gives a date only when both readings give it (none as they stand: `forclusion_start_unread` `<kind>:same_day`),
    the professional prescription the earliest incident either reading dates. Goldens `pack-forclusion-same-day-table`
    (changed: 4 246,66 €, no interest, no date) and `pack-schedule-same-day-contract-table` (new, in the card's
    fixture); the rescheduling's effect on both loan packs says such a table keeps the calculation provisional.
  - **The pre-start bound** (`_acquired`): before our start, the two years run from the first instalment of the table
    in force before the restart, the earliest incident the walk dates — never from the earlier restart's own day
    (round 6) nor from the contract's date (round 5) —: the note's detail names that first due date
    (`<kind>:<cause>:<first due date>[:<restart>:<kind>]`), the card words it; a first restart within two years of the
    contract table's first instalment is read as one of a contract at most two years old.
  - **Tests** killing the reviewer's survivors V4 (the capital held on the replacement's own day), V22 (an instalment
    due on its eve) and V26 (a replacement the day after the first due date replaces the table); the fix's own mutants
    all killed but two equivalents (the replaced reading's lower bound, `_last_reached`'s floor: the replaced reading
    dates nothing on the table, and the put-in-place reading's notes are kept only when both readings agree).

- **Review round 8** (2026-12-21; ADR-0015 « M3b-4 « consumer instalment loan » review round 8 », one line per finding):
  - **A table rebuilt from the contract's terms** (`ScheduleLine.rebuilt`, `schedule.from_terms`, `replay._window`;
    founder question 19's note): the contract's own table — every recorded replacement replaces it whatever its day,
    never read both ways (the reviewer's DB file: `schedule_replaced`, « le tableau d'amortissement qu'il met en place
    n'est pas importé », no forclusion date, where round 7 said « nos données ne disent pas si ce tableau est celui
    qu'il met en place ou celui qu'il remplace » beside Conditions' « reconstitué à partir des conditions du
    contrat »). The harness gains `schedule: {from_terms: <item>}`; `pack-schedule-same-day-contract-table` and five
    cases saying « rebuilt from the contract » use it (only the first one's result changes); a DB-path test; the
    rescheduling's effect on the fact form says « Un tableau importé dont la première échéance […] ».
  - **The pre-start bound and the tape** (`_acquired`, `_tape_floor`; founder question 21): the two years before our
    start run from the table's first instalment only on a restart's own table or the contract's own (rebuilt), from the
    contract's date on an imported one (`contract_before_start`); a replacement the tape alone reports after the
    window's floor and by the table's first due date leaves the start unread — no date (the reviewer's 2020 contract:
    2025-01-05 → 2027-01-05 « garde le point de départ précédent » with measures or without, none now). Goldens
    `pack-forclusion-restart-before-start-imported`, `pack-forclusion-tape-before-table`; the tape fact's note says «
    il ne reporte pas le point de départ », never « sans effet ».
  - **A cut reading** (`_incident`, `_next_due`, `_first_incident`, `limitation.Unknown`; founder question 20,
    OQ-121): a reading stopped before through by a replacement not imported, hors calcul or our servicing end, without
    an incident, is unread from the earliest day its incident can fall on (the cut's day for a replaced table, else the
    table's next due date), none when the acceleration comes first: the professional prescription gets no date
    (2025-09-30 → 2030-09-30 from the acceleration before), nor the forclusion's base reading
    (`forclusion_incident_unread`; golden `pack-forclusion-incident-unread`: 2025-12-10 → 2027-12-10 before).
  - **Tests** killing round 7's W2, W10 (a replacement before the table's first due date and one on it) and W14 (two
    before it); the fixes' mutants M1-M28 and K1-K10 killed (M2, M12, M13, M21, K9 and K10 by tests added for them:
    the first replacement of a rebuilt table, the prescription ignoring the tape, a tape fact named with its own date, a
    cut's bound capped at a later replacement, the card's note list, a tape fact's own kind).
- **Review round 9** (2026-12-27; ADR-0015 « M3b-4 « consumer instalment loan » review round 9 », one line per finding):
  - **A restart on our start's own day** (card: `before_start`, `incident_before_start`, `contract_before_start`): the
    engine's test is « on or before our start », the card said « il précède la reprise »; now « il date au plus tard du
    jour de la reprise, et […] », and the rescheduling's effect on the fact form « daté au plus tard du jour de la
    reprise ».
  - **The tape's note** (card: `tape`, `replaced`): « date au plus tard du jour de la première échéance », never «
    précède »; for the start before a restart, « du tableau d'amortissement lu par le calcul » (imported, or rebuilt from
    the contract's terms), « enregistré » only where the table is always an import (`forclusion_restart_unread`).
  - **Same texts, same round**: `forclusion_restart_unread`'s « depuis » dropped (the file hors calcul or our servicing
    ended before the restart too); `forclusion_restart_after_acquired` « tenu sans effet sur la forclusion par défaut »;
    `forclusion_restart_before_start` says on which table the incident after it is read, never where the forclusion
    starts; `_tape_replacements`: a tape fact on a recorded replacement's day and of its kind is that agreement, never
    noted « connu du seul fichier du cédant » (no date, status or figure changes).
  - **OQ-121** on the consumer packs' forclusion lines (migrations regenerated in place), a test comparing the list with
    CALCULATION_RULES and the card.
  - **Tests** killing round 8's survivors O2, O3, O4, O5, O12, O27 (engine) and Q2 (card).
- **Review round 10** (2026-12-27; ADR-0015 « M3b-4 « consumer instalment loan » review round 10 », one line per
  finding):
  - **A payment a file hors calcul does not impute** (`allocation_outside_engine`, every pack): dated on its own date
    (`CashEvent.days`, a bank payment's earlier date), the detail holding the day the file is hors calcul from, the day
    the calculation counts the payment from, its kind and its id; the card says « paiement du […] : non imputé par le
    calcul (dossier hors calcul depuis le […]). », the day it is counted from when it differs, « avoir appliqué le […] »
    of a credit note, never « postérieur ». Golden `pack-payments-hors-calcul`, `test_engine_hors_calcul_cash`, a
    database-path test. No figure changes.
  - **The notice's notes** (`payment_moved`, `payment_taken_back`, `payment_moves_beyond_three`) name a payment booked
    before our start by its own date, never our start.
  - **Tests** killing round 9's survivors A1, A2, A5, A6 and A13.
- **Review round 11** (2026-12-27; ADR-0015 « M3b-4 « consumer instalment loan » review round 11 », one line per
  finding):
  - **A notice's delay that ended before our start reads our payments at their own dates** (`CashEvent.made_on`,
    `readings.in_time`), never at the ledger's, our start: made by the last day, a payment is there, whatever a bank
    return since; made after it, it is not. The payments before our start are imputed on it in the order of their own
    dates. No acceleration of the loan is there when a delay is read, nor another loan's after its last day. Golden
    `pack-notice-before-start-late-payment`, `pack-notice-before-start-returned-payment`;
    `test_engine_pre_start_payments` (two properties: the ledger's date and a payment's own give the same file; the
    delay's reading against an oracle); a database-path test. For M3b-3's branch too, at the rebase.
  - **Tests** killing round 10's survivors O4, O5, O6 and O8.

## 12. As built, on M3b-3's final head (2026-12-29; ADR-0015 « M3b-4 « consumer instalment loan »: on M3b-3's final head »)

The slice of `ada067f` on `d9fcb54`. Against the sections above:
- **§5.1**: a payment is one whatever its allocations (`forclusion_returned_payment` names it once); a loan whose own
  contract is outside its pack's span is read to our start only (`replay._stop`, cause `outside_coverage`); the payments
  before our start are imputed in the order of the days they were credited, then as posted (`replay._booked_order`), under
  these packs only (review round 11 did so on every pack, value dates included).
- **§5.2**: the note is written where the loan's accelerations of a day are decided (`_decide_day`), from the counted
  one's own notice, each one's where two of that day count.
- **§2, §4**: `coverage.contract_date_before` holds for one loan of a file by its own date (`rules.outside_contract_dates`).
- **§7**: a third migration, `20261213090200_consumer_loan_schedule_import.sql`: `public.import_schedule` takes the table a
  recorded rescheduling or measures put in place, whose capital and first due date are not the contract terms'.
- **§6**: the import form's two labels and the refusal's sentences name a rescheduling's table (M3b-3's words since §14).
- **§8**: two golden cases (`pack-payment-in-two-allocations-returned`, `pack-payment-partly-returned-named-once`),
  `test_consumer_payments`, a database path for each of the split payment and the rescheduling's table, consumer cases of
  a waiver from origin. Gone, held by the stack below: the slice's `test_engine_hors_calcul_cash`, five tests of
  `test_engine_pre_start_payments` and two of `test_engine_readings`.
- **§11, review round 11**: the readings of a delay ended before our start are M3b-3's; no acceleration is read on a file
  hors calcul from our start.

## 13. As built, on M3b-3's verified head (2026-12-29; the same ADR-0015 block)

From `d9fcb54` to `92b16be`, M3b-3's last head:
- **Engine**: only what the two share. A loan's capital not yet due reads M3b-3's sums (`_Run.capital_after`), on the eve
  of a replacement where its table was replaced; the payments by their id are read on demand (`_Run.cash_by_id`), so the
  readings of a delay, which share one replay now, never see another's.
- **§8**: four golden cases of M3b-3's verified corrections on the consumer pack (`pack-payment-rest-beside-a-part-returned`,
  `pack-payment-refund-back-in-the-delay`, `pack-payment-refund-back-after-the-delay`,
  `pack-payment-part-refunded-two-dates`), two of them on the card; the 50k nightly also with every acceleration at nine
  readings (`LOAN_PENDING=3`, `test_consumer_loan_scale_integration.py`).
- **§7**: a fourth migration, `20261213090300_pending_files_probe.sql`: M3b-3's `private.engine_mark_pending_files` asks
  its first question of an index only it can use, entry by entry (its text and that condition, `enable_bitmapscan = off`);
  M3b-3's own since (§14).
- **§9**: timed again, `docs/benchmarks/engine.md` « M3b-4 on M3b-3's final head ».

## 14. As built, fix round 1 on the stack (2026-12-29; the same ADR-0015 block, « Fix round 1 on the stack »)

- **Base**: still `92b16be`; M3b-3's own fix round 1 (`f0e8b38`) is in this slice's commit until the last rebase, where it
  leaves the diff. §7's fourth migration is gone (M3b-3's `20261211090700`) and the third is M3b-3's `20261211090600` and
  the surendettement measures; r2 of the professional pack is M3b-3's.
- **§5.1**: of a payment the bank took back in part, what the loan still has of it paid from the payment's date, up to
  what it had on the day read (`replay._incident_arrears`); the rest never paid (OQ-118). The note
  `forclusion_returned_payment` ends with `part` or `steps` when the payment did not leave whole in one day.
- **§6**: an imported table is « importé », whichever it is.
- **§8**: two golden cases more (`pack-forclusion-payment-returned-in-part`, `pack-payment-refund-away-on-the-last-day`).

## 15. As built, fix round 2 on the stack (2026-12-30; the same ADR-0015 block, « Fix round 2 on the stack »)

- **Base**: still `92b16be`; M3b-3's fix round 2 (`38dd832`) is in this slice's commit too, until the last rebase, where it
  leaves the diff. What §5.1 and review rounds 5 to 8 built for a table replaced is M3b-3's text since, for every loan
  pack; kept here: the surendettement measures as a replacement (`replay.REPLACEMENTS`), the consumer's words on the card
  and the second reading of a table due first on a replacement's day (`_reading`, which `_window` reads; `_windows` is
  gone).
- **§5.1**: an acceleration dated before the replacement that put the recorded table in place is not read on it, on the
  consumer packs too (`acceleration_before_table`, which names measures `<date>:surendettement_measures`). What the bank
  left of a payment, allocated again once the file is hors calcul, is the file's only debt's (`replay._outside`); of
  several debts, the note `forclusion_returned_payment` ends with `unread`.
- **§8**: three golden cases more (`pack-notice-before-rescheduling-table`, `pack-notice-before-measures-table`,
  `pack-forclusion-part-left-hors-calcul`).

## 16. As built, fix round 3 on the stack (2026-12-30; the same ADR-0015 block, « Fix round 3 on the stack »)

- **Base**: still `92b16be`; M3b-3's fix rounds 3 and 4 (`b57e5e2`, `8a3d0ae`: the second, tests alone) are in this slice's
  commit too, until the last rebase, where they leave the diff.
- **§5.1**: a rescheduling, or measures, recorded since the loan's table was imported never put it in place
  (`Facts.since_import`, which `_window` reads; the second reading of a table due first on a replacement's day is for one
  recorded before the import). Where the recorded table may be the one its own replacement put in place, an acceleration
  before that replacement gives no start (OQ-121).
- **§6**: « Conditions » reads a replaced table from the file's facts (`tableReplacedOn`), asks for the new one only where the
  reasons do; the import form says an imported table is read as that of the last rescheduling, plan or measures recorded
  before it.
- **§8**: one golden case more (`pack-rescheduled-again-before-first-instalment`).

## 17. As built, on M3b-3's final head, `bd60f5b` (2026-12-30; ADR-0015 « M3b-4 « consumer instalment loan »: on M3b-3's final head, `bd60f5b` »)

- **Base**: `bd60f5b`. What §14 to §16 say is carried for M3b-3 has left the slice's diff; `20261213090200` adds the
  surendettement measures to `20261211090600`'s `import_schedule`, nothing else.
- **§5.1**: the first unpaid instalment is one rule (`replay._walk`) for the forclusion and the professional
  prescription: the payments since our start on the oldest instalments; what our opening owes read by component and as
  one sum, a late or legal interest included, the earlier date (OQ-121, question 37 of the stack); an instalment since
  our start at what the run booked of it; a sum a correction adds since as our opening's, the day it is booked. The
  professional prescription has no date where our opening owes more than the instalments of a table put in place carry,
  nor on a table due first on a replacement's own day (question 39 of the stack; §10's question 19). A rule that starts
  again after an event reads what falls due from that day on.
- **§6**: the import form's hint and a rescheduling's effect on the fact form warn against importing the new table on a file
  whose calculation stops before it.
- **§8**: no golden case more; `pack-notice-before-start-returned-payment`'s forclusion is a month earlier (by component).

Carried on `d03e448`, M3b-3's last head (same ADR block, « Carried on M3b-3's last head »):

- **Base**: `d03e448`, M3b-3's fix rounds 6 and 7; this slice's `_walk` stays the one reading, their behaviour and rows in it.
- **§5.1**: a sum a correction adds is read before the payments of its day; booked from the acceleration on, or once the
  file is hors calcul, our servicing ended or the table replaced, on the last day read, after its payments, so that a
  forclusion may turn out acquired before a restart. An instalment due from our start on may owe the interest the run booked
  of it, never the interest our opening declares. What the bank left of a payment, allocated again since, pays from the day
  it was credited.
- **§6**: both reasons of a table replaced, « Conditions » and a rescheduling's effect on a consumer loan ask for the table of
  the last rescheduling dated before the day the file's figures stop, surendettement measures' included.
- **§8**: no golden case more, none changed.

Fix round 1 of the stacking, on `3ef4f12`, M3b-3's last head (same ADR block, « Fix round 1 of the stacking »):

- **Base**: `3ef4f12`, M3b-3's fix rounds 8 and 9: texts and rows alone, no product code.
- **§5.1**: the note of a returned payment reads what it was imputed on as if nothing had been booked since, with what the
  reading day knows of the other payments and the instalments fallen due by then (`_Read.known`, `booked_by`). A month the
  table suspends, 0,00 € due, is no instalment of the reading, the forclusion's and the professional prescription's.
- **§6**: the import form and a rescheduling's effect say not to import the table of one dated the very day the file stops
  being computed either.
- **§8**: no golden case more, none changed.

Fix round 2 of the stacking, on `3ef4f12` still (same ADR block, « Fix round 2 of the stacking »):

- **§5.1**: the note of a returned payment also reads what another one, taken back after the last day read, was allocated
  once a correction was booked. A sum a correction gives back of a credit of the contract's interest comes off what is left
  of that credit, never off an instalment. The next instalment an unread incident may fall on, and the first one the two
  years run from before our start, are never a month the table suspends (`_asks`).
- **§8**: no golden case more, none changed.

Fix round 3 of the stacking, on `bbadaec`, M3b-3's fix round 10 (same ADR block, « Fix round 3 of the stacking »):

- **Base**: `bbadaec`, M3b-3's fix round 10: of another loan, what fell due since a payment made before our start is counted
  in each division (its plan's §5.2 3).
- **§5.1**: what the bank left of a payment paid from the day the payment was credited, allocated that day or later, on the
  sums the payment paid and in the same order, a cost or a late interest in its place (`_Run._imputed`); of one taken back
  by the day read and again after it, what the file had of it on that day is what is read.
- **§8**: no golden case more, none changed.

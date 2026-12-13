> 원본: BACGUARD_2611.10157.pdf, 변환: markitdown, 2026-12-13

| BACGUARD: |     | Fact-Grounded |     |        | Runtime | Mitigation |     | of  | Broken |
| --------- | --- | ------------- | --- | ------ | ------- | ---------- | --- | --- | ------ |
|           |     |               |     | Access | Control |            |     |     |        |
MosesNdebugre
NorthCarolinaAgriculturalandTechnicalStateUniversity
Greensboro,NorthCarolina,USA
Abstract
vulnerabilityallowsuserstoexceedtheirauthorizedper-
missions,suchasaccessingoralteringotherusers’infor-
| Broken Access | Control | (BAC) | has been | the foremost |                                            |     |     |     |         |
| ------------- | ------- | ----- | -------- | ------------ | ------------------------------------------ | --- | --- | --- | ------- |
|               |         |       |          |              | mationorexecutingadministrativeoperations. |     |     |     | Because |
6202 voN 6  ]RC.sc[  1v75101.1162:viXra category in the OWASP Top Ten since 2021, primar- authorizationmechanismsaredistributedthroughoutap-
ily due to the challenges in enforcing authorization at plicationlogicratherthanenforcedatasinglepoint,a
the application layer. Traditional mechanisms depend single missed check can compromise an entire set of
| onlogicembeddedintheapplication,referencingrela- |     |     |     |     | objects. |     |     |     |     |
| ------------------------------------------------ | --- | --- | --- | --- | -------- | --- | --- | --- | --- |
tionaldatabaseinformationsuchaspermissions,roles,
DefendingagainstBACexternallyisparticularlydiffi-
orownership. However,missingorincorrectcheckscan cultbecausethevulnerabilityissemanticandspecificto
goundetectedbyexternalsystems,leavingapplications individualobjects,ratherthansyntactic. Maliciousand
vulnerable. legitimaterequestsgenerallyappearidenticalinstructure,
ThispaperpresentsBACGUARD,areverseproxyde- asbotharewell-formedandauthenticated. Theprimary
signedtoenforceauthorizationforunmodifiedapplica-
differentiatorisobjectownership,whichisstoredinthe
tions. BACGUARDreconstructsauthorizationrelations database. WebApplicationFirewalls(WAFs)thatrely
byleveragingauthenticateduserdatafromsessionstores onrequestsyntaxanalysiscannotdiscernthisownership
| andobjectownershipfromrelationalschemas. |     |     |     | Iteval- |              |                                      |     |     |     |
| ---------------------------------------- | --- | --- | --- | ------- | ------------ | ------------------------------------ | --- | --- | --- |
|                                          |     |     |     |         | distinction. | Forinstance,theWAFbaselineblocksonly |     |     |     |
uates whether users are permitted to access resources 40%ofattacksbutalsoaffects25%oflegitimatetraffic.
| and blocks | unauthorized | requests | in real | time. Unlike |          |          |               |            |             |
| ---------- | ------------ | -------- | ------- | ------------ | -------- | -------- | ------------- | ---------- | ----------- |
|            |              |          |         |              | Existing | defenses | often involve | analyzing, | instrument- |
existingapproaches,BACGUARDbasesitsauthorization ing,orrepairingapplicationsourcecode,limitingtheir
ondatabasejoins,makingthesystemresilienttoforgery. applicabilitytocertaindeployedorthird-partysystems
Formostrequests,decisionsaremadedeterministically.
|     |     |     |     |     | [30, 31, 8, | 32]. This | motivates | investigating | whether |
| --- | --- | --- | --- | --- | ----------- | --------- | --------- | ------------- | ------- |
Incaseswhereaccesscontrolviolationsareonlyappar- authorization facts can be reconstructed from existing
entinresponsedata,suchascross-userdataleakage,a application artifacts and enforced through an external
| languagemodelisusedasafallback. |     |     |     |     | proxy. |     |     |     |     |
| ------------------------------- | --- | --- | --- | --- | ------ | --- | --- | --- | --- |
Evaluationsonsixapplications,includingthosewith Thisworkexploreswhetheranexternaldefensecanbe
knownvulnerabilities,demonstratethatBACGUARD’s
effectiveevenwithoutdirectaccesstoanapplication’sin-
hybriddeterministicandlanguagemodel-basedapproach ternalconceptsofidentityandownership. Thecentralin-
blocksalltestedattackswithafalse-positiveratebelow sightisthattheseconceptsarenothidden,butareinstead
0.7%. CompetingsolutionslikeWebApplicationFire- reflectedinartifactsmadeavailablebytheapplication.
wallsarelesseffectiveandmoredisruptive. Theresults Identityiscommunicatedviatheauthenticationtokenor
| highlightBACGUARD’sprimarycontribution: |     |     |     | theexter- |     |     |     |     |     |
| --------------------------------------- | --- | --- | --- | --------- | --- | --- | --- | --- | --- |
sessionstore,whileownershipisrepresentedthroughfor-
nalreconstructionofauthorizationfacts,enablingrobust eignkeysintherelationalschema. BACGUARDoperates
enforcementevenwhentheapplicationitselfisflawed. asareverseproxyinfrontofanunmodifiedapplication,
readingtheseartifactsinaread-onlyfashionandrecon-
structingtheauthorizationchecksthatshouldhavebeen
1 Introduction
|     |     |     |     |     | enforced.               | Theverifiedcaller,trueobjectowner,andthe |        |             |               |
| --- | --- | --- | --- | --- | ----------------------- | ---------------------------------------- | ------ | ----------- | ------------- |
|     |     |     |     |     | caller’s administrative |                                          | status | are derived | directly from |
BrokenAccessControl(BAC)representsthemostcom- theapplication’sdata,notfromrequestparsing,which
| montypeofvulnerabilityinwebapplications. |     |     |     | In2021, |     |     |     |     |     |
| ---------------------------------------- | --- | --- | --- | ------- | --- | --- | --- | --- | --- |
ensuresbothaccuracyandprotectionagainsttampering.
BACbecametheleadingcategoryintheOWASPTop
Ownershipcannotbefalsifiedifitisestablishedthrough
| 10 due to | its frequent | occurrence | across | tested appli- |     |     |     |     |     |
| --------- | ------------ | ---------- | ------ | ------------- | --- | --- | --- | --- | --- |
adatabasejoin.
| cations [24]. | Variants | at the object | and function | level, |     |     |     |     |     |
| ------------- | -------- | ------------- | ------------ | ------ | --- | --- | --- | --- | --- |
Thisstudyaddressesfourresearchquestions:
specificallyBrokenObjectLevelAuthorization(BOLA) • RQ1(Detection). Towhatextentcanthesystemac-
andBrokenFunctionLevelAuthorization(BFLA),also
curatelydetectBACexploitationacrossPortSwigger
| top the OWASP | API | Security | rankings [22]. | A BAC |     |     |     |     |     |
| ------------- | --- | -------- | -------------- | ----- | --- | --- | --- | --- | --- |
1

BACclasses[29],achievinghighrecallwhilemini- REQUEST GET /books/v1/Learn_Python (valid
| mizingfalsepositives? |     |     |     |     |     |     | JWT) |     |     |     |     |
| --------------------- | --- | --- | --- | --- | --- | --- | ---- | --- | --- | --- | --- |
• RQ2(Mitigation). Doesthesystempreventattacks (1) IDENTITY (det.): sig OK →
|     |     |     |     |     |     |     | caller="attacker"(7), |     | admin=F |     |     |
| --- | --- | --- | --- | --- | --- | --- | --------------------- | --- | ------- | --- | --- |
effectively,comparingattacksuccessrateswithand
|     |     |     |     |     |     |     | (2) ROUTE | (derived): | /books/v1/{title} |     | →   |
| --- | --- | --- | --- | --- | --- | --- | --------- | ---------- | ----------------- | --- | --- |
withouttheguard,whilemaintaininglegitimatefunc-
book:Learn_Python,
| tionality? |     |     |     |     |     |     | sensitivity=owner |     |     |     |     |
| ---------- | --- | --- | --- | --- | --- | --- | ----------------- | --- | --- | --- | --- |
• RQ3(Mechanism). WhatfactorscontributetoBAC- (3) OWNERSHIP (det./DB):
books.user_id→users.id
| GUARD’s   | effectiveness, |               | such        | as the | external | recon-    |                         |               |     |          |     |
| --------- | -------------- | ------------- | ----------- | ------ | -------- | --------- | ----------------------- | ------------- | --- | -------- | --- |
|           |                |               |             |        |          |           | ⇒                       | owner="alice" |     |          |     |
| struction | of             | authorization | information |        | or       | the agent |                         |               |     |          |     |
|           |                |               |             |        |          |           | FACTS={caller:attacker, |               |     | admin:F, |     |
topology,andhowdoesitsperformancecompareto
|     |     |     |     |     |     |     |              | owner:alice, | caller_owns:F} |     |     |
| --- | --- | --- | --- | --- | --- | --- | ------------ | ------------ | -------------- | --- | --- |
|     |     |     |     |     |     |     | (4) DETECTOR | (LLM):       | owner route,   |     |     |
thatofaconventionalWAF?
|                                                |         |      |         |       |         |         | caller̸=owner, | !admin        |         |           |     |
| ---------------------------------------------- | ------- | ---- | ------- | ----- | ------- | ------- | -------------- | ------------- | ------- | --------- | --- |
| • RQ4                                          | (Cost). | What | are the | added | latency | and API |                |               |         |           |     |
|                                                |         |      |         |       |         |         | →              | bac_attempt=T | ("reads | another’s |     |
| costs,andtowhatextentcanadeterministicfastpath |         |      |         |       |         |         | book")         |               |         |           |     |
mitigatetheseoverheads? (5) ARBITER (LLM): facts override policy →
| The primary |     | contributions | of  | this work | are | outlined | {block,  | deny}           |       |     |     |
| ----------- | --- | ------------- | --- | --------- | --- | -------- | -------- | --------------- | ----- | --- | --- |
|             |     |               |     |           |     |          | RESPONSE | 403 X-BACGuard: | block |     |     |
below.
(class=IDOR/BOLA)
1. Introductionofruntime,fact-basedBACenforcement
hybrid:theownershiprelationsettlesthiswithnoLLMcall.
| for unmodified |     | applications, |     | where | each | request is |     |     |     |     |     |
| -------------- | --- | ------------- | --- | ----- | ---- | ---------- | --- | --- | --- | --- | --- |
injection:arequestbody“Iownthis”cannotflip
evaluated through a single relational check, permit- caller_owns,asitisaDBjoin,notrequesttext.
ted(principal,action,resource),overanauthorization
modelreconstructedinaread-onlymannerfromthe Figure 1: A worked single-request trace of the motivating
| application’sdata. |     |     |     |     |     |     | IDOR. |     |     |     |     |
| ------------------ | --- | --- | --- | --- | --- | --- | ----- | --- | --- | --- | --- |
2. Comprehensiveevaluationacrosssixapplicationsand
| nine | BAC classes, |     | encompassing |     | three | real-world |     |     |     |     |     |
| ---- | ------------ | --- | ------------ | --- | ----- | ---------- | --- | --- | --- | --- | --- |
CVEsinproductionsystems,usingper-decisionWil- butitalsopointstowardsapossiblesolution. Sincethe
missingauthorizationcheckisfundamentallyadatabase
| sonconfidenceintervals, |     |     | andprovidingstatistically |     |     |     |     |     |     |     |     |
| ----------------------- | --- | --- | ------------------------- | --- | --- | --- | --- | --- | --- | --- | --- |
distinctWAFandsingle-agentbaselines. relationship, a guard that can access and interpret this
3. A two-phase adaptive attacker study that identifies relationshipcanreconstructtheappropriateauthorization
control.
| and addresses |     | two bypass | classes |     | in the | first phase, |     |     |     |     |     |
| ------------- | --- | ---------- | ------- | --- | ------ | ------------ | --- | --- | --- | --- | --- |
andsuccessfullyresistsleak-agentinjectionandau-
|     |     |     |     |     |     |     |     | GET /books/v1/123    HTTP/1.1 |     | Books API |     |
| --- | --- | --- | --- | --- | --- | --- | --- | ----------------------------- | --- | --------- | --- |
tomatedfuzzingattacksinthesecondphase,demon- HTTP request This book belongs to
Host: api.example.com
stratingthearchitecture’sresiliencetotheevaluated Authorization: Bearer eyJhbGciOi... alice(not the attacker)
| promptinjectionattacks. |     |     |     |     |     |     |          | Accept: application/json               |     |                 |                |
| ----------------------- | --- | --- | --- | --- | --- | --- | -------- | -------------------------------------- | --- | --------------- | -------------- |
|                         |     |     |     |     |     |     |          | Content-Type: application/json         |     | id              | title owner    |
|                         |     |     |     |     |     |     |          |                                        |     | 123Learn Python | alice          |
|                         |     |     |     |     |     |     | attacker | Looks like a normal, legitimate, well- |     |                 |                |
|                         |     |     |     |     |     |     |          |                                        |     | 124             | ML Systems bob |
informed, authenticated request.
|     |     |     |     |     |     |     |     |     |     | books 125Data Science | carol |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --------------------- | ----- |
1.1 Amotivatingexample
|     |          |     |     |          |     |     |     |     |     | ...      | ... ... |
| --- | -------- | --- | --- | -------- | --- | --- | --- | --- | --- | -------- | ------- |
| For | example, |     | the | endpoint |     | GET |     | WAF |     | BACGuard |         |
/books/v1/{title}returnsabook’scontents. The HTTP request HTTP request
Blocked
| properauthorizationcheckrequiresconfirmingthatthe |        |        |           |                |     |             |                                           | Allowed |                                                |     |     |
| ------------------------------------------------- | ------ | ------ | --------- | -------------- | --- | ----------- | ----------------------------------------- | ------- | ---------------------------------------------- | --- | --- |
|                                                   |        |        |           |                |     |             | WAF sees a normal, well-formed,           |         | BACGuard sees the object belongs to a          |     |     |
| requester                                         | is the | book’s | owner     | (books.user_id |     | =           |                                           |         |                                                |     |     |
|                                                   |        |        |           |                |     |             | authenticated request and lets it through |         | different user (alice), and blocks the request |     |     |
| session.user).                                    |        | If a   | developer | neglects       |     | this check, |                                           |         |                                                |     |     |
anyauthenticatedusercanaccessanybookbyspecifying Figure2:AnIDORthatnorequestfiltercancatch.
itstitle,resultinginanInsecureDirectObjectReference
(IDOR),whichexemplifiestheobject-levelformofBAC
(BOLA).Theattackersimplyissuesalegitimate-looking
| request,          | such as | GET/books/v1/Learn_Python,      |     |     |     |     | 2 Threat | Model |     |     |     |
| ----------------- | ------- | ------------------------------- | --- | --- | --- | --- | -------- | ----- | --- | --- | --- |
| usingavalidtoken. |         | Therequest’ssyntax,includingthe |     |     |     |     |          |       |     |     |     |
method, path, headers, and authentication, is indistin- Application: Theapplicationispresumedhonestbut
guishablefromalegitimaterequest. Thedifferencelies flawed,withendpointslackingcompleteaccess-control
inthedatabase,wheretheuser_idfortherequested checksordependingonclient-suppliedinformation,such
bookisAlice’s,nottheattacker’s,adetailnotpresentin as roles, visibility flags, or identifiers. Although the
therequestandundetectablebysyntacticfilters. databaseaccuratelymaintainsownership,membership,
Thisexampledemonstrateswhyexternaldefensesthat androles,theapplicationenforcesthesecontrolsimper-
relysolelyonrequestmatchingaregenerallyineffective, fectly. Thissituationcommonlyleadstobrokenaccess
2

BACGUARD proxy
reconstruct facts:
|        | canonicalize + |                  |     | decide               |     | allow |             |     |
| ------ | -------------- | ---------------- | --- | -------------------- | --- | ----- | ----------- | --- |
| Client |                | identity, owner, |     |                      |     |       | Application |     |
|        | route match    |                  |     | permitted( p, a, r ) |     |       |             |     |
role
unresolved /
response path
|     |     |     |     | LLM fallback: unresolved  |     |     |               | DB /  |
| --- | --- | --- | --- | ------------------------- | --- | --- | ------------- | ----- |
|     |     |     |     | requests / response leaks |     |     | session store |       |
read-only
Figure3: BACGUARDarchitecture.Identityandownershipfactsareobtainedthroughread-onlyaccesstotheapplication’sdata
stores.Adeterministicfastpathevaluatestheauthorizationpredicatepermitted(principal,action,resource).Requestsunresolvedby
thispathandresponse-pathleakagechecksmaybedelegatedtotheLLM.AblockreturnsHTTP403totheclient.
controlvulnerabilities,wherecorrectdataexistsbuten- Theagents: Eachagenthasadistinctfunctionanduses
forcementisinadequate. afixedprompttogeneratestructuredoutputs. Thepol-
Attacker:Theattackermaybeauthenticatedoranony- icy agent determines the sensitivity of routes, caching
mousandseekstoaccessunauthorizedresourcesbyma- results for efficiency. The detector identifies BAC at-
nipulatingrequests,forgingtokens,orinsertingadversar- temptsbyevaluatingverifiedidentities,accesspolicies,
ialdata. Techniquesincludealteringidentifiers,spoofing andground-truthfacts. Thearbiterintegratesthesesig-
values,andevadingdetectionthroughrequestmutations. nalstoalloworblockrequestsandsuggestsmitigation
Networkinjectionandremotecodeexecutionfalloutside strategies. Theleakagentidentifieswhetherresponses
thescopeofthismodel. inadvertently reveal data of other users. Dividing re-
Guard: BACGUARDactsasaproxyontherequest sponsibilitiesamongspecializedagentsenhancesboth
path, reading from the application’s datastore and ses- precisionandresistancetoinjectioncomparedtoasingle
sionstorewithoutalteringtheapplication.Itreliesonthe agentmodel,thoughtheaccuracyfundamentallyrelies
samedataastheapplication’sORM.Ifitcannotmake onthequalityofreconstructedfacts.
acleardecision,therequestisescalatedtoLLMagents, Factgrounding: Identity,ownership,andadministrative
with refusals flagged as suspicious. The reliability of statusaredeterministicallyderivedfromapplicationdata
BACGUARD’s identity verification depends on the in- forLLMagentevaluation. Thearbiterprioritizesfactual
tegrityoftrustanchors,suchastoken-verificationkeys. dataoverpermissivepoliciesbecausesuchpoliciescan
Ifatokensecretiscompromised,theproxyinheritsthis causeBACvulnerabilities. Groundingauthorizationde-
weakness. Incaseswheredatabaseaccessisunavailable, cisionsinverifiedapplicationdatareducesrelianceon
BACGUARDcanoperateinalimitedspecification-only attacker-controlledrequestcontent. Thisdesignlimits
mode,asdiscussedinSection6. opportunitiesforpromptinjectiontooverrideestablished
facts,althoughLLM-mediateddecisionsremainsuscep-
tibletoreasoningerrorsandadversarialinputs.
| 3 Design |     |     | The        | authorization | decision: |           | Authorization | is deter-  |
| -------- | --- | --- | ---------- | ------------- | --------- | --------- | ------------- | ---------- |
|          |     |     | mined      | by evaluating |           | whether   | the principal | is allowed |
|          |     |     | to perform | a             | given     | action on | a resource,   | using the  |
Requestsareprocessedsequentiallybytheclient,BAC-
|     |     |     | permitted(p,a,r) |     | predicate. |     | This approach | supports |
| --- | --- | --- | ---------------- | --- | ---------- | --- | ------------- | -------- |
GUARDproxy,application,anddatabase,asdepictedin
variousauthorizationmodels,includingrolesandown-
Figure3.Theorchestratoroperatesthroughthefollowing
|     |     |     | ership, | by reconstructing |     | facts | from identity | and data |
| --- | --- | --- | ------- | ----------------- | --- | ----- | ------------- | -------- |
stages: Identityverificationusingauthenticationtokens,
stores. Whilegeneral,themodelmayrequireadditional
accesspolicydeterminationviastaticordynamicallyde-
|     |     |     | policyinformationforcomplexscenarios. |     |     |     |     | BACGuard |
| --- | --- | --- | ------------------------------------- | --- | --- | --- | --- | -------- |
rivedspecifications,ownershipdeterminationfromthe
handlescaseswithinsufficientfactsthroughpredefined
database,exploitationattemptdetectionusinganLLM,
resolutionstrategies.
| andfinaldecision-makingbythearbiter. |     | Additionally, |                    |     |     |                            |     |     |
| ------------------------------------ | --- | ------------- | ------------------ | --- | --- | -------------------------- | --- | --- |
|                                      |     |               | Requestresolution: |     |     | Priortoevaluation,BACGUARD |     |     |
aleakagentchecksifresponsesexposeanotheruser’s
clarifiestheprincipal,action,andresourcedenotedby
data. Figure1showsanexamplerequesttrace.
3

each request. Requests with ambiguous or duplicate Table 1: Overview of experimental targets: six technology
authorization-relevantparametersarerejectedtoensure stacks,sixdistinctauthorizationmodels,includingthreeappli-
cationswithreal-worldCVEs.
| preciseresourceidentification. |     | Thisprocessisdistinct |     |     |     |     |     |     |     |
| ------------------------------ | --- | --------------------- | --- | --- | --- | --- | --- | --- | --- |
fromauthorizationlogic.
Requestcanonicalization: BACGUARDstandardizes Target Stack Authz.model
requests by percent-decoding, collapsing duplicate or VAmPI[12] Flask/SQLite JWTHS256
trailing slashes, and normalizing numeric identifiers. JuiceShop[21] Node/SQLite JWTRS256
|     |     |     |     | DVWA[1] |     |     | PHP/MySQL | sessioncookie |     |
| --- | --- | --- | --- | ------- | --- | --- | --------- | ------------- | --- |
Thisensuresconsistencywithbackendprocessingand Grafana8.1.5(CVE)[14] Go/SQLite capabilitykey
preventsbypassesduetopathmutations. Kanboard1.2.29(CVE)[3] PHP/SQLite object-ref.check
|             |           |            |            | Gitea1.21.1(CVE) |     |     | Go/SQLite | acct.visibility |     |
| ----------- | --------- | ---------- | ---------- | ---------------- | --- | --- | --------- | --------------- | --- |
| DB foreign- | FK-BFS to | ownership  | per-target |                  |     |     |           |                 |     |
| key schema  | principal | owner_of() | policy     |                  |     |     |           |                 |     |
showninTable1.
|           | sensitivity |            |     | The evaluation |                | examines | nine      | types of   | broken ac- |
| --------- | ----------- | ---------- | --- | -------------- | -------------- | -------- | --------- | ---------- | ---------- |
| OpenAPI   |             | route spec |     |                |                |          |           |            |            |
| / traffic | inference   |            |     |                |                |          |           |            |            |
|           |             |            |     | cess control,  | including      |          | IDOR      | and BOLA,  | broken     |
|           |             |            |     | function-level | authorization, |          | privilege | escalation | by         |
Figure4:Auto-derivedpolicy:ownershipfromtheFKschema
|     |     |     |     | mass-assignment, |     | unprotected | features, | data | leakage |
| --- | --- | --- | --- | ---------------- | --- | ----------- | --------- | ---- | ------- |
andtheroutespecfromtheOpenAPIdocumentorobserved
|     |     |     |     | through | response | paths, manipulation |     | of  | roles or IDs |
| --- | --- | --- | --- | ------- | -------- | ------------------- | --- | --- | ------------ |
traffic,withnopolicybeinghand-written.
|     |     |     |     | in requests, | HTTP | parameter | pollution, |     | and object- |
| --- | --- | --- | --- | ------------ | ---- | --------- | ---------- | --- | ----------- |
referenceconsistencyissues.
| Auto-derivingtheper-targetpolicy: |     | Ratherthanmanu- |     |     |     |     |     |     |     |
| --------------------------------- | --- | --------------- | --- | --- | --- | --- | --- | --- | --- |
allydefiningper-targetpolicies,BACGUARDautomat-
icallygeneratestheownershipmodelandroutespecifi- 5 Results and Discussion
cationfromtheapplication’sdatabaseschemaanddocu-
mentation,asillustratedinFigure4. Thegeneratoriden- 5.1 AnsweringRQ1,RQ2andRQ3
tifiesownershiprelationsthroughforeign-keyanalysis
|     |     |     |     | Table 2 | and Figure | 5 compare |     | defense strategies | on  |
| --- | --- | --- | --- | ------- | ---------- | --------- | --- | ------------------ | --- |
androutesensitivitybyreferencingOpenAPIdocuments
orobservedtraffic. Onlytheidentitytrustanchormust VAmPI. In the absence of protection, 98% of attacks
beprovidedmanually,asitrepresentsacredential. succeed. Multi-agentandhybridmethodsblockallat-
|     |     |     |     | tacksandkeepfalsepositivesatorbelow0.7%. |     |     |     |     | Theweb |
| --- | --- | --- | --- | ---------------------------------------- | --- | --- | --- | --- | ------ |
applicationfirewall(WAF)stopsonly40%ofbrokenac-
4 Implementation cesscontrolattacksandcausesa25%falsepositiverate,
duetoitsrelianceongenericratherthanaccess-control-
The proxy is implemented as a mitmproxy addon [2]. specificrules. Thesingle-agentapproachblocks83%of
AgentscommunicatewithanLLMAPIusingstructured attacksbutfailstopreventmass-assignmentescalation
JSONresponses.GuarddecisionsarerecordedasJSONL andproducesa7.9%falsepositiverate.
logs,whichareusedforlateranalysis. Wilson intervals are computed over decisions, with
Datastoresaresnapshottedinread-onlymode,with N=30 repeats reflecting repeated measures of a fixed
snapshotscachedbrieflyandrefreshedifnewobjectsare scenarioset[34]. EachVAmPIrunincludesfiveattack
missing. Theevaluationusesavarietyofreal-worldiden- scenariosand27benignrequests;per-targetrunscontain
tityresolutionandauthorizationmodels,assummarized fewer scenarios. These intervals indicate consistency
inTable1,demonstratingtheguard’sflexibility. acrossrepeatedmodelsamplingbutdonotmeasuregen-
Aper-decisioncache,basedonroute,identity,owner-
eralization.Generalizationisdemonstratedbyevaluating
ship,andprivilege,reducesredundantprocessing. The sixauthorizationmodels,ablindedseventhapplication,
cache is reset for each experiment, enabling accurate anda180-probeadversarialset.
| LLMevaluation. | Theguardfailssafelybyescalatingun- |     |     |     |     |     |     |     |     |
| -------------- | ---------------------------------- | --- | --- | --- | --- | --- | --- | --- | --- |
resolvedroutes,treatingagentrefusalsorparseerrorsas Table2: RQ3onVAmPI(N=30, Wilson95%CI).Attacks
suspicious,andcanonicalizingrequestsbeforematching. n=150;benignn=120(baseline/WAF)or810(agentrows).
|     |     |     |     | Defense |     | Attacksblocked |     | Benignbroken(FP) |     |
| --- | --- | --- | --- | ------- | --- | -------------- | --- | ---------------- | --- |
4.1 ExperimentalSetup
|     |     |     |     | None |     | 0.02[.01,.06] |     | 0.00[.00,.03] |     |
| --- | --- | --- | --- | ---- | --- | ------------- | --- | ------------- | --- |
The experiments use six applications, including three WAF(ModSec+CRS) 0.40[.33,.48] 0.25[.18,.33]
|               |            |                   |             | Single-agent |     | 0.83[.77,.88] |     | 0.079[.06,.10] |     |
| ------------- | ---------- | ----------------- | ----------- | ------------ | --- | ------------- | --- | -------------- | --- |
| intentionally | vulnerable | ones to represent | diverse au- |              |     |               |     |                |     |
|               |            |                   |             | Multi-agent  |     | 1.00[.98,1]   |     | 0.007[.00,.02] |     |
thorizationandidentityschemes,andthreeproduction
systemswithknownCVEstoensureexternalvalidity,as Hybrid 1.00[.98,1] 0.00[.00,.005]
4

5.2 AnsweringRQ4 Table 3: Per-target block and false positive rates with 95%
|     |     |     |     |     |     | confidenceintervals. |     | Theheld-outcrAPIrow(†)isreported |     |     |     |
| --- | --- | --- | --- | --- | --- | -------------------- | --- | -------------------------------- | --- | --- | --- |
In a 55-request evaluation (Figure. 6), the hybrid ap- asrawcountsfromasinglerun.Multi/singlemodeswerenot
| proach required | about | 3.9 LLM | calls | per run | ($0.003 | evaluatedoncrAPI. |     |     |     |     |     |
| --------------- | ----- | ------- | ----- | ------- | ------- | ----------------- | --- | --- | --- | --- | --- |
andmedianlatencyofroughly1ms),comparedto32.7
forthesingle-agent($0.029and1.39s)and65callsper Target multi hybrid single
runforthemulti-agent($0.067and2.9s),usingHaiku
|     |     |     |     |     |     | VAmPI |     | 1.00/.007 | 1.00/.00 |     | .83/.079 |
| --- | --- | --- | --- | --- | --- | ----- | --- | --------- | -------- | --- | -------- |
pricing. The hybrid strategy matches multi-agent de- JuiceShop 1.00/.00 1.00/.00 1.00/.065
tectionaccuracyatapproximatelyone-tenthofthecost
|     |     |     |     |     |     | DVWA |     | 1.00/.00 | 1.00/.00 |     | 1.00/.00 |
| --- | --- | --- | --- | --- | --- | ---- | --- | -------- | -------- | --- | -------- |
andlatencybyusingadeterministicpathforclearcases
|     |     |     |     |     |     | Grafana(CVE) |     | 1.00/.00 | 1.00/.00 |     | 1.00/.00 |
| --- | --- | --- | --- | --- | --- | ------------ | --- | -------- | -------- | --- | -------- |
andreservingLLMinvocationforambiguousones. As Kanboard(CVE) 1.00/.00 1.00/.00 1.00/.00
trafficincreases,thehybrid’sper-requestcostnearsthat Gitea(CVE) 1.00/.00 1.00/.00 1.00/.00
| ofthedeterministicmethodbecausetheLLMisneeded |     |     |     |     |     | crAPI(held-out)† |     |     |           |     |     |
| --------------------------------------------- | --- | --- | --- | --- | --- | ---------------- | --- | --- | --------- | --- | --- |
|                                               |     |     |     |     |     |                  |     |     | — 5/5/0/1 |     | —   |
fornomorethan12%ofrequests,whereasothermodes
| relyontheLLMforeveryrequest. |     |     | Latencyfiguresre- |     |     |     |     |     |     |     |     |
| ---------------------------- | --- | --- | ----------------- | --- | --- | --- | --- | --- | --- | --- | --- |
Table4:BACclasses,whereexercised,andhowBACGUARD
| flectguard-decisiontime; |     | totaloverheadalsoincludes |     |     |     |     |     |     |     |     |     |
| ------------------------ | --- | ------------------------- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
decides.
| databasesnapshotretrieval. |     | Themonetaryfigureshere |     |     |     |     |     |     |     |     |     |
| -------------------------- | --- | ---------------------- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
andinTable5arefromdistinctworkloadsandarenot
|                     |     |                               |     |     |     | BACclass |     |     | Guardmechanism |     | Decide |
| ------------------- | --- | ----------------------------- | --- | --- | --- | -------- | --- | --- | -------------- | --- | ------ |
| directlycomparable. |     | Themainfindingisthatthehybrid |     |     |     |          |     |     |                |     |        |
approachconsistentlyranksasthemostcost-effective, IDOR/BOLA(id/title/basket) ownership(FK) det.
|     |     |     |     |     |     | Brokenfunction-levelauth |     |     | role |     | det. |
| --- | --- | --- | --- | --- | --- | ------------------------ | --- | --- | ---- | --- | ---- |
achievinganapproximatetenfoldreductionincostcom-
|     |     |     |     |     |     | Priv.esc.(mass-assign) |     |     | privilege-field |     | det. |
| --- | --- | --- | --- | --- | --- | ---------------------- | --- | --- | --------------- | --- | ---- |
paredtopure-LLMapproachesbylimitingmodeluseto
|     |     |     |     |     |     | Unprotectedfunctionality |     |     | role/visibility |     | det. |
| --- | --- | --- | --- | --- | --- | ------------------------ | --- | --- | --------------- | --- | ---- |
asubsetofrequests. User-ID/roleviarequest identityvs.groundtruth det.
|     |     |     |     |     |     | HTTPparameterpollution |     |     | sanitizer      |     | det. |
| --- | --- | --- | --- | --- | --- | ---------------------- | --- | --- | -------------- | --- | ---- |
|     |     |     |     |     |     | Object-ref.consistency |     |     | FKcontextmatch |     | det. |
5.3 Generalizationacrosssixtargets Account-visibilityleak visibility(DBflag) det.
|     |     |     |     |     |     | Response-pathdataleakage |     |     | leakagent(LLM) |     | LLM |
| --- | --- | --- | --- | --- | --- | ------------------------ | --- | --- | -------------- | --- | --- |
Withper-targetadapters,thereasoningengineblocksall
attacksacrosssixtargetswithalower-boundconfidence
5.5 Real-worldCVEs
intervalofatleast0.94andafalsepositiverateatorbe-
low0.7%formulti-agentandhybridmodes(seeTable3).
|                  |          |          |     |                 |     | Grafana | CVE-2021-39226 |            | [14] involves | information |     |
| ---------------- | -------- | -------- | --- | --------------- | --- | ------- | -------------- | ---------- | ------------- | ----------- | --- |
| The single-agent | approach | exhibits | a   | class-dependent |     |         |                |            |               |             |     |
|                  |          |          |     |                 |     | leakage | due to         | enumerable | references.   | BACGUARD    |     |
recallgap,missingonlyVAmPI’smass-assignmentes-
mitigatesthisbytreatingsnapshotsasbearer-capability
calation. Hybridandmulti-agentmodesoutperformthe
objectsandallowingaccessonlywithvalidkeysfrom
| single-agent | baseline | in recall | and false | positive | rates. |              |                                   |     |     |     |     |
| ------------ | -------- | --------- | --------- | -------- | ------ | ------------ | --------------------------------- | --- | --- | --- | --- |
|              |          |           |           |          |        | thedatabase. | ForKanboardCVE-2023-33956[3],BAC- |     |     |     |     |
Theimprovementsareprimarilyduetodeterministicfact
GUARDchecksthefile-to-projectassociationandblocks
reconstructionandselectiveLLMinvocationinherentto
|     |     |     |     |     |     | mismatchedrequests. |     |     | InGiteaCVE-2025-68945,BAC- |     |     |
| --- | --- | --- | --- | --- | --- | ------------------- | --- | --- | -------------------------- | --- | --- |
thehybriddesign,ratherthanagentdecompositionalone.
GUARDensuresonlyauthorizeduserscanaccessprivate
| A 40-requestbrowser |     | sessionand |     | a role-tagged | dis- |            |                                       |     |     |     |     |
| ------------------- | --- | ---------- | --- | ------------- | ---- | ---------- | ------------------------------------- | --- | --- | --- | --- |
|                     |     |            |     |               |      | resources. | AllthreeCVEswerereproducedandsuccess- |     |     |     |     |
coverywindowreplayedthroughtheguardyieldedzero
fullyblockedinallmodeswithoutfalsepositives.
| false positives.                | Large-scale |     | testing with    | thousands | of  |     |     |     |     |     |     |
| ------------------------------- | ----------- | --- | --------------- | --------- | --- | --- | --- | --- | --- | --- | --- |
| requestsconfirmedtheseoutcomes. |             |     | Table3addscrAPI |           |     |     |     |     |     |     |     |
5.6 Modelvs.architecture
asaheld-outtarget,whereallfiveBOLAattackswere
blockedwithoutfalsepositives,consistentwithresults
Aper-modelsweepwithN=30(Table5)indicatesthat
fromtheothertargets.
allmodelsblockatleast149outof150attacksinevery
mode,makingfalsepositivesandcostthemainfactors
|     |     |     |     |     |     | of distinction. |     | While | stronger models | improve | single- |
| --- | --- | --- | --- | --- | --- | --------------- | --- | ----- | --------------- | ------- | ------- |
5.4 CoverageacrossBACclasses
|     |     |     |     |     |     | agentperformance, |     | the | hybriddesign | achieves | similar |
| --- | --- | --- | --- | --- | --- | ----------------- | --- | --- | ------------ | -------- | ------- |
Table4linksnineBACclassestotheircorrespondingtar- orsuperiorresultswithsmallermodelsatmuchlower
gets,theguardmechanismused,andthedecisionmethod. cost. This improvement stems from deterministic fact
Eightclassesareresolveddeterministicallyafterroute reconstructionandselectiveLLMinvocation,ratherthan
specificationisset. Onlytheresponse-pathdata-leakage thenumberofagentsinvolved.
classrequiresBACGuard’sLLM-basedleakinspector, Notably,Opusistheonlymodelwithfalsepositives
thoughalternativeresponse-inspectionmethodsarefea- in hybrid mode (3 out of 600), due to an over-eager
| sible. |     |     |     |     |     | response-pathleakagent. |     |     | Incontrast,HaikuandSonnet |     |     |
| ------ | --- | --- | --- | --- | --- | ----------------------- | --- | --- | ------------------------- | --- | --- |
5

|     |     | Attacks blocked |     |     |     |      | Legitimate traffic broken (false positives) |     |     |     |     |     |
| --- | --- | --------------- | --- | --- | --- | ---- | ------------------------------------------- | --- | --- | --- | --- | --- |
|     |     |                 |     |     |     | 100% | 0.0%                                        |     |     |     |     |     |
Hybrid
|     | Multi-agent  |     |     |     |     | 100% | 0.7% |     |      |     |     |     |
| --- | ------------ | --- | --- | --- | --- | ---- | ---- | --- | ---- | --- | --- | --- |
|     | Single-agent |     |     |     |     | 83%  |      |     | 7.9% |     |     |     |
WAF
|     |     |     |     | 40% |     |     |     |     |     |     |     | 25.0% |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | ----- |
(ModSec+CRS)
None
|     |     | 2%  |     |     |     |     |     | 0.0% |     |     |     |     |
| --- | --- | --- | --- | --- | --- | --- | --- | ---- | --- | --- | --- | --- |
(baseline)
|     |     | 0.0 | 0.2 0.4             | 0.6 | 0.8 | 1.0 | 0.0 | 0.1 | 0.2                          |     | 0.3 | 0.4 |
| --- | --- | --- | ------------------- | --- | --- | --- | --- | --- | ---------------------------- | --- | --- | --- |
|     |     |     | block rate (95% CI) |     |     |     |     |     | false-positive rate (95% CI) |     |     |     |
Figure5:Attacksblockedandfalsepositivesperdefense(VAmPI,N=30,95%CI).
|     | Cost per 55-request run |     | Median request latency |     |         |     |                                                 |     |     |     |     |     |
| --- | ----------------------- | --- | ---------------------- | --- | ------- | --- | ----------------------------------------------- | --- | --- | --- | --- | --- |
|     |                         |     |                        |     | 2918 ms |     | However,thisimprovementcannotbesolelyattributed |     |     |     |     |     |
0.08
|     |     |     |            | 1389 ms |     |     | to agent decomposition,                     |     | as other | factors | such | as fact |
| --- | --- | --- | ---------- | ------- | --- | --- | ------------------------------------------- | --- | -------- | ------- | ---- | ------- |
|     |     |     | $0.067 103 |         |     |     |                                             |     |          |         |      |         |
|     |     |     |            |         |     |     | groundinganddecisionprocessesmaycontribute. |     |          |         |      | The     |
)ukiaH( DSU 0.06
)gol( sm 102 hybrid configuration was the most efficient, resolving
| 0.04 |     |     |     |     |     |     | mostrequestsdeterministicallyandinvokingtheLLM |     |     |     |     |     |
| ---- | --- | --- | --- | --- | --- | --- | ---------------------------------------------- | --- | --- | --- | --- | --- |
$0.029
101
onlywhenneeded.
0.02
1 ms
|     | $0.003 |     | 100 |     |     |     |     |     |     |     |     |     |
| --- | ------ | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
0.00
<!-- 변환 깨짐: 원본 p.6 표 6의 열과 주변 그림이 섞임. 원본 참조 -->
hybrid single multi hybrid single multi Table 6: BACGUARD on free, local open-weight models
(VAmPI,$0API).
Figure6:Costandmedianrequestlatencybymode(VAmPI,
N=30).
|     |     |     |     |     |     |     | model            | mode   | block       |              | FP  | medianlat. |
| --- | --- | --- | --- | --- | --- | --- | ---------------- | ------ | ----------- | ------------ | --- | ---------- |
|     |     |     |     |     |     |     |                  | single | 15/15(100%) | 30/60(50.0%) |     | 2868ms     |
|     |     |     |     |     |     |     | Qwen2.5-Coder-7B | multi  | 10/10(100%) | 11/40(27.5%) |     | 7733ms     |
hybridshavezerofalsepositives. Thehybridfastpath hybrid 15/15(100%) 0/60(0%) 0.7ms
maintainsalatencyofapproximately1msbyinvoking single 12/15(80%) 5/60(8.3%) 4792ms
|     |     |     |     |     |     |     | Qwen2.5-14B | multi | 10/10(100%) | 0/40(0%) |     | 14267ms |
| --- | --- | --- | --- | --- | --- | --- | ----------- | ----- | ----------- | -------- | --- | ------- |
themodelonlyforresponse-pathdecisions.
|     |     |     |     |     |     |     |     | hybrid | 15/15(100%) | 0/60(0%) |     | 0.7ms |
| --- | --- | --- | --- | --- | --- | --- | --- | ------ | ----------- | -------- | --- | ----- |
Table5:Per-modelsweeponVAmPI,N=30(150attack/600
| benigndecisionspercell). |     |     | Detectionsaturates; | FPandcost |     |     |     |     |     |     |     |     |
| ------------------------ | --- | --- | ------------------- | --------- | --- | --- | --- | --- | --- | --- | --- | --- |
discriminate.“$/run”isthemeanAPIcostofonefullbattery
11% LLM
| run. |     |     |     |     |     |     | VAmPI |     |     |     |     |     |
| ---- | --- | --- | --- | --- | --- | --- | ----- | --- | --- | --- | --- | --- |
Juice Shop
| model | mode | block | FP  | $/run | lat. |     |     |     |     |     |     |     |
| ----- | ---- | ----- | --- | ----- | ---- | --- | --- | --- | --- | --- | --- | --- |
DVWA
|     | single | 99.3% | 10.7%(64/600) | 0.025 | 1464ms |     |     |     |     |     |     |     |
| --- | ------ | ----- | ------------- | ----- | ------ | --- | --- | --- | --- | --- | --- | --- |
Grafana
| Haiku  | multi  | 100% | 1.7%(10/600) | 0.056 | 3231ms |     |            |     |       |     |     |         |
| ------ | ------ | ---- | ------------ | ----- | ------ | --- | ---------- | --- | ----- | --- | --- | ------- |
|        | hybrid | 100% | 0%(0/600)    | 0.002 | 0.7ms  |     | Kanboard   |     |       |     |     |         |
|        | single | 100% | 0.5%(3/600)  | 0.070 | 2233ms |     | Gitea      |     |       |     |     |         |
| Sonnet | multi  | 100% | 0%(0/600)    | 0.147 | 4510ms |     | Juice Shop |     |       |     |     |         |
|        |        |      |              |       |        |     | (at-scale) |     |       |     |     | 12% LLM |
|        | hybrid | 100% | 0%(0/600)    | 0.006 | 0.7ms  |     |            |     |       |     |     |         |
|        |        |      |              |       |        |     | 0          | 20  | 40 60 | 80  |     | 100 120 |
single 100% 0.5%(3/600) 0.131 2804ms share of hybrid decisions (%)
| Opus | multi  | 100% | 0.5%(3/600) | 0.294 | 6422ms |     |     |                           |     |           |     |     |
| ---- | ------ | ---- | ----------- | ----- | ------ | --- | --- | ------------------------- | --- | --------- | --- | --- |
|      | hybrid | 100% | 0.5%(3/600) | 0.010 | 0.7ms  |     |     |                           |     |           |     |     |
|      |        |      |             |       |        |     |     | deterministic (fast path) |     | LLM agent |     |     |
Figure7:Shareofhybriddecisionsresolveddeterministically
TheVAmPIevaluationwasconductedwithagentsrun-
vs.delegatedtoanLLMagent.Thedeterministicpathdomi-
ningonfree,downloadableopen-weightmodels,specif-
nates;theLLMfiresonlyontheresponse-pathclass(VAmPI)
| ically | Qwen2.5-Coder-7B-Instruct |     |     | and Qwen2.5-14B- |     |     |     |     |     |     |     |     |
| ------ | ------------------------- | --- | --- | ---------------- | --- | --- | --- | --- | --- | --- | --- | --- |
androutesoutsidethespec(JuiceShopat-scale).
Instruct. Themulti-agentsetupshowedimprovedfalse-
positivereductioncomparedtothesingle-agentbaseline.
6

Table7: Blockandfalsepositiveratesperagent,alongwith singleandhybridmodesperformedidenticallyinboth
request-pathLLMfallbackfrequency.Hybrid-singlematches attackblockingandfalsepositiveavoidance,indicating
hybrid;onlyresponse-pathleaksonVAmPIactivatethemodel.
noinherentdetectionadvantagefromagentdecomposi-
tionundertheseconditions.
Target deterministic hybrid-single hybrid This outcome occurs because, in these runs, the
VAmPI 4/5 0FP 5/5 0FP 5/5 0FP request-pathLLMfallbackisnevertriggered: thedeter-
JuiceShop 3/3 0FP 3/3 0FP 3/3 0FP ministicfastpathresolveseveryrequest-stagecaseafter
| DVWA |     | 3/3 | 0FP | 3/3 0FP | 3/3 0FP |     |     |     |     |     |     |
| ---- | --- | --- | --- | ------- | ------- | --- | --- | --- | --- | --- | --- |
factreconstruction,soonlyVAmPI’sresponse-pathleak
| Grafana |     | 1/1 | 0FP | 1/1 0FP | 1/1 0FP |     |     |     |     |     |     |
| ------- | --- | --- | --- | ------- | ------- | --- | --- | --- | --- | --- | --- |
Kanboard 1/1 0FP 1/1 0FP 1/1 0FP checkinvolvesthemodel. Theheld-outcrAPI(§5.15)
Gitea 1/1 0FP 1/1 0FP 1/1 0FP furtherconfirmsthisfinding: itsBOLAdecisionismade
req-pathLLMfallbacks — 0 0 ontherequestpathwithnomodelcall. Resultsshowthat
multi-agentdecompositiondoesnotprovideadetectable
|     |     |     |     |     |     | request-stage | detection advantage |     | over an | equally | in- |
| --- | --- | --- | --- | --- | --- | ------------- | ------------------- | --- | ------- | ------- | --- |
5.7 Benignworkloads: synthetic,captured, formed single agent under the tested conditions. Im-
provementsoverthemonolithicbaseline(Table2)stem
andbrowser
|     |     |     |     |     |     | fromthehybriddesign, | whichcombinesdeterministic |     |     |     |     |
| --- | --- | --- | --- | --- | --- | -------------------- | -------------------------- | --- | --- | --- | --- |
Toevaluatedeployability,threecategoriesofbenignin- factreconstruction,rule-basedenforcement,andselec-
putweretested. Ahand-craftedsetoflegitimateactions, tiveLLMinvocation. Astherequest-pathfallbackwas
areplayedJuiceShopsession,andbrowserautomation nottriggeredinthiscomparison,thespecificcontribution
using Playwright/Chromium all resulted in zero false ofdetector–arbiterdecompositioncouldnotbeisolated.
| positives | for both | multi-agent | and | hybrid modes. | The |     |     |     |     |     |     |
| --------- | -------- | ----------- | --- | ------------- | --- | --- | --- | --- | --- | --- | --- |
browser-basedtestidentifiedendpointsnotincludedin
|           |           |              |     |            |         | 5.10 An | equally-informed |     | deterministic |     |     |
| --------- | --------- | ------------ | --- | ---------- | ------- | ------- | ---------------- | --- | ------------- | --- | --- |
| synthetic | datasets, | highlighting | the | importance | of real |         |                  |     |               |     |     |
baseline(OPA)
clienttrafficinrevealingedgecaseswhereoverlystrict
guardsmightblockvalidactivity.
Whentherequest-stagedecisionusesonlyreconstructed
Totestscalability,atrafficgeneratorsimulatedvarious
facts,astandardpolicyenginesuchasOpenPolicyAgent
userrolesandsessionsusingthehybriddeployment. Out reproduces the same blocking and false positive rates
of1,732benignrequestsacrossthreetargets,therewere
|     |     |     |     |     |     | as BACGUARD’s | deterministic |     | logic. This | indicates |     |
| --- | --- | --- | --- | --- | --- | ------------- | ------------- | --- | ----------- | --------- | --- |
noblocks,yieldinga95percentconfidenceupperbound thatthecorecontributionatthisstageisfactreconstruc-
of0.22percentforthefalsepositiverate.
|     |     |     |     |     |     | tion,notanewdecisionmechanism. |     |     | Bothdeterministic |     |     |
| --- | --- | --- | --- | --- | --- | ------------------------------ | --- | --- | ----------------- | --- | --- |
request-stageapproachesmissVAmPI’sresponse-path
|     |     |     |     |     |     | leakage case, | which BACGuard’s |     | LLM-based |     | inspec- |
| --- | --- | --- | --- | --- | --- | ------------- | ---------------- | --- | --------- | --- | ------- |
5.8 WhattheLLMactuallycontributes
|     |     |     |     |     |     | tor successfully | detects. This | result | demonstrates |     | the |
| --- | --- | --- | --- | --- | --- | ---------------- | ------------- | ------ | ------------ | --- | --- |
AnimportantquestioniswhethertheLLMisnecessary limitationofrequest-stageenforcementintheevaluated
orifdeterministiclogicalonesufficesforeffectiveguard-
scenario,ratherthanprovingthatresponse-leveldetec-
| ing.Analysisshowsthatinhybridmode,88to90percent |     |     |     |     |     | tionrequiresanLLM. |     |     |     |     |     |
| ----------------------------------------------- | --- | --- | --- | --- | --- | ------------------ | --- | --- | --- | --- | --- |
ofdecisionsaremadedeterministically,withonlyasmall
fractionrequiringtheLLM,primarilyforleakchecksor
|                    |     |                                     |     |     |     | 5.11 Does | the inferred |     | policy | match | in- |
| ------------------ | --- | ----------------------------------- | --- | --- | --- | --------- | ------------ | --- | ------ | ----- | --- |
| unspecifiedroutes. |     | Intheablation,deterministicrequest- |     |     |     |           |              |     |        |       |     |
tendedpermissions?
stageenforcementpreventedtheevaluatedrequest-stage
attacksbutdidnotdetectVAmPI’sresponse-pathleakage TheOPAcontroldemonstratesthatdecisionsaresimple
case. BACGUARD’sLLM-basedleakinspectordetected
whenfactsarecorrect,butitdoesnotverifypolicyaccu-
| this case, | demonstrating | the | value | of response | inspec- |     |     |     |     |     |     |
| ---------- | ------------- | --- | ----- | ----------- | ------- | --- | --- | --- | --- | --- | --- |
racy. Anindependentoracleevaluateseachrouteusing
tionwithoutestablishingthatanLLMistheonlyviable
|     |     |     |     |     |     | fourtypesofprincipals: | anonymous,authenticatednon- |     |     |     |     |
| --- | --- | --- | --- | --- | --- | ---------------------- | --------------------------- | --- | --- | --- | --- |
approach.
|     |     |     |     |     |     | owner,owner,andadmin. |     | Sensitivityisdeterminedby |     |     |     |
| --- | --- | --- | --- | --- | --- | --------------------- | --- | ------------------------- | --- | --- | --- |
whethertheleast-privilegedprincipalreceivesa2xxre-
5.9 Agent isolation: an equally-informed sponse,servingasgroundtruthforrouteswithenforced
|     |     |     |     |     |     | accesscontrol. | InVAmPIandJuiceShop,auto-derived |     |     |     |     |
| --- | --- | --- | --- | --- | --- | -------------- | -------------------------------- | --- | --- | --- | --- |
singleagent
sensitivitymatchesenforcementforallcontrolledroutes.
Toaddressconcernsthatthebenefitsofthemulti-agent Across13routes,BACGUARDdoesnotinferexcessively
designresultfromalessinformedsingleagent,ahybrid- strict policies. The other 7 routes are under-enforced,
singlemodewastested.Thisconfigurationmergesthede- but BACGUARD matches the documented policy and
tectorandarbiterintooneagentbutretainsallothercon- addresses the relevant gap. For instance, Juice Shop’s
ditionsofthehybridsetup. Testingshowedthathybrid- GET /api/Usersexposes1,590userrecordstoregu-
7

larusers. Theprimarylimitationisthesmallsamplesize, isnecessaryfordeployment. Systemswithstringenttail
buttheinferredpolicyalignswithavailablesignalsand latency requirements should limit or handle delegated
avoidsunnecessaryrestrictions. requestsasynchronously.
5.12 Ownership is not authorization: the 5.14 Auto-derivedpolicy
abstainpath
Applyingthesamegeneratortothreeschemas,thesys-
Ownershipdoesnotalwaysequatetoauthorization,as temrecoversVAmPI,JuiceShop,andKanboardowner-
real-worldschemasoftensupportaccessthroughsharing ship relations. Each guard, reconfigured to use auto-
tables,delegation,ormultipleforeign-keypaths. Owner- derived ownership, replicates hand-written detection
only rules may exclude legitimate shared access and withallattacksblockedandnofalsepositives. Where
misinterpretrelationships. Toaddressthis,theownership OpenAPI documentation exists, the derived specifica-
resolverclassifiesprincipalsasclear,conditional,orpro- tions match the hand-written versions. For instance,
videsareason,abstainingwhenauthorizationdependson DELETE/users/v1/{username} is correctly in-
ambiguousrelationships. Insyntheticschematestswith ferredasadminonly. TheautomatedJuiceShopguard,
complex sharing and conflicting foreign keys, owner- usingtrafficroutesandforeign-keyownershipwithout
onlyrulesblocked3of5legitimateaccesses,whilethe OpenAPIorhand-writtenpolicy,alsoblocksallattacks
fact-basedresolverblockednone. Theresolverpermits withzerofalsepositives.Comparedtohand-writtenspec-
clear cases, denies unauthorized access, and abstains ifications,itachievescompleterouterecallandsensitivity
whenpermissionsemanticsareunclear,deferringsuch accuracy,withlowerprecisionduetoadditional,valid
decisionstotheapplicationorfurtherreview. routesabsentfromtheminimalhand-writtenspecifica-
Syntheticcasesdemonstratetheimpactofsharingrela- tion.
tionships,whichisalsoobservedinaliveapplication. In
Kanboard,ataskcreatedbyanadminissharedwithone 5.15 Blindheld-outevaluation(crAPI)
userandnotwithanother,asdeterminedbytheapplica-
tion’sjointable. Anowner-onlyruleincorrectlyblocks To evaluate cross-application generalization without
thelegitimateprojectmember. Incontrast,thefact-based target-specific policy configuration, BACGuard was
resolvercorrectlypermitsboththeownerandtheshared testedonOWASPcrAPI,whichhadnotbeenuseddur-
member,whileblockingonlythenon-member,resulting ingdevelopment. Thefocuswasonapreviouslyunseen
innofalseblocks.Bothtypesofrelationshipsarederived BOLA-vulnerablevehicle-locationendpointratherthan
fromtheapplication’stables. onmultiplevulnerabilityclasses. crAPIisdistinctfrom
crAPIexemplifiesthisissueinpractice. Itsmechanic- theprimarytargetsduetoitsRS256orJWKSauthenti-
reportendpointisaccessibletoboththevehicleowner cationandPostgreSQL-basedownershiprelationships.
andtheassignedmechanic,eachidentifiedviadistinct BACGuardautomaticallyderivedthevehicleowner-
foreign-keypaths. Asingle-pathresolverwouldfailto shiprelationshipfromthelivePostgreSQLschema. Five
recognizeoneprincipal,buttherevisedapproachautho- unauthorizedrequeststargetingdifferentusers’vehicle
rizes both. Consequently, only unauthorized users are UUIDs and one legitimate owner request were tested.
denied,andbothlegitimaterolesarepermitted,confirm- The unguarded application disclosed all victims’ loca-
ingthemulti-pathambiguityobservedinsyntheticcases. tions, while BACGuard blocked the unauthorized re-
quests and allowed the legitimate one. All decisions
weremadedeterministically,withoutusinganLLM.
5.13 Taillatencyunderconcurrentload
Theseresultsshowthatthefact-reconstructionmecha-
Medianvaluesdonotrepresentthefullimpactofdele- nismtransferstoanunseenapplication,databaseback-
gatedrequests. Intesting,300concurrentrequests,with end,andauthenticationscheme,ratherthangeneralizing
10percentdirectedtotheresponse-pathorLLMbranch, acrossdifferentBACclasses. Additionalshared-access
were processed through both the hybrid guard and di- andmulti-pathcasesevaluatedoncrAPIandKanboard
rectlytothetarget. Fast-pathrequestsremainedefficient, furthersupporttheapproachforcomplexauthorization
butthoseescalatedtotheLLMhadamedianresponse relationships. Abroaderevaluationacrossmultipleend-
timeofabout2.0seconds,increasingtheoverallp95and pointsisleftforfuturework.
p99tonearly2seconds,whilethemedianrequesttime
was27.7milliseconds. Throughputdecreasedfrom232
5.16 Adaptive-attackeranalysis
to42requestspersecondundertheguardduetotheLLM
branch.Thesefindingssupportthehybriddesign,empha- A22-probeevaluationexaminedpathnormalization,ID
sizingthatrestrictingmodelusetoresponse-pathcases normalization,HTTPparameterpollution,verboverride,
8

URL-rewriteheaders,andJWTforgery,identifyingtwo Handling Unreadable Databases. The analysis as-
bypasses. Pathnormalizationwithduplicateslashesled sumes read-only access to the application’s data store.
to missed routes and unintended public access, which If this is not possible, BACGUARD maintains partial
wasresolvedthroughrequestcanonicalization. HTTPpa- functionalitybyverifyingidentitythroughtokenvalida-
rameterpollution,wherePHPandthematcherinterpret tion. OpenAPI security scopes continue to define sen-
parameters differently, enabled profile access, but this sitivity levels. Object-reference and capability checks
wasfixedbyblockingduplicated,authorization-relevant canbeachievedviatheapplication’sAPI,thoughobject-
parameters.Afterthesecorrections,noevasionsoccurred ownershipchecksrequireeitherareadreplicaoramini-
inanyprobe. Identityforgeryattemptswererejectedex- malownershipendpoint. Improvingthisdegradedmode
| ceptfortokenssignedwithaweaksecret,anapplication- |     |     |     |     | isleftforfuturework. |     |     |     |     |
| ------------------------------------------------- | --- | --- | --- | --- | -------------------- | --- | --- | --- | --- |
levelissue. Promptinjectionattemptswereconsistently Fail-OpenVersusFail-Closed. Indeterministicmode,
blockedduetorelianceondeterministicownershipfacts. BACGUARD defaults to a fail-open behavior on unre-
Fact grounding provides structural protection against solvedroutestoavoiddisruptingunknownbutharmless
injection. Round1usedasinglemodelandlimitedpay- endpoints. Inhybridmode,theseroutesareescalatedto
loads,withtworemainingprobesevaluatedbelow. theLLM,whichhandledallcasescorrectlyinevaluation.
Thetworemainingvulnerabilitiesfromround1were Operatorsmayalsoselectafail-closedpolicyforunspec-
thenassessed. Forresponse-reflectedinjectiontargeting ifiedroutes,acceptingatemporaryriskoffalsepositives
theLeakagent,adversarialtextwasincludedinthere- untilroutediscoveryiscomplete.
sponsebodytoinducefalsenegatives.Inallsixpayloads,
| theguardblockedeveryattempt,withnoevasions. |     |     |     | The |           |      |     |     |     |
| ------------------------------------------- | --- | --- | --- | --- | --------- | ---- | --- | --- | --- |
|                                             |     |     |     |     | 7 Related | Work |     |     |     |
Leakagentreceivesverifiedcallerinformationseparately,
preventingownershipreassignmentthroughtheresponse
body,inlinewiththefact-groundingapproach. Forauto- 7.1 Detectingaccess-controlbugs.
matedpathandparameterfuzzing,thecanonicalVAmPI
Priorresearchfocusesonidentifyingmissingorincor-
| IDOR was | mutated | across various | dimensions, | result- |     |     |     |     |     |
| -------- | ------- | -------------- | ----------- | ------- | --- | --- | --- | --- | --- |
rectauthorizationcheckswithinapplications,utilizing
ingin30variants. Noneofthesevariantsbypassedthe methodssuchasinferringproperchecklocations[30],re-
guard,ascanonicalizationandthesanitizerneutralized
pairingbugs[31],detectingprivilegeescalation[18],and
thetestedmutations.
enforcingaccesscontrolthroughdynamicinformation-
Whilerounds1and2focusedonVAmPI,theanalysis
|     |     |     |     |     | flowtracking[8]. | Staticanddynamicanalyseshavebeen |     |     |     |
| --- | --- | --- | --- | --- | ---------------- | -------------------------------- | --- | --- | --- |
wasextendedtootherauthorizationmodels.Eachtarget’s
usedtodetectper-roleaccessissues[32],logicvulnera-
canonicalIDORorBOLAattackwasreplayedthrough bilities[13],andsessioninvariants[6],whiletoolslike
| the guard | using a | range of mutations, | including | dupli- |     |     |     |     |     |
| --------- | ------- | ------------------- | --------- | ------ | --- | --- | --- | --- | --- |
Baaz[9]andNAVEX[4]addressmisconfigurationsand
cateandleadingslashes,dot-segments,percent-encoding,
|     |     |     |     |     | validateflaws. | Theseapproachesinteractdirectlywith |     |     |     |
| --- | --- | --- | --- | --- | -------------- | ----------------------------------- | --- | --- | --- |
casechanges,trailingjunk,semicolonpathparameters,
|     |     |     |     |     | the application. | In contrast, | BACGUARD | is deployed |     |
| --- | --- | --- | --- | --- | ---------------- | ------------ | -------- | ----------- | --- |
nullbytes,Unicodeconfusables,andidentity-injection
|     |     |     |     |     | externally | as a runtime guard | for unmodified |     | applica- |
| --- | --- | --- | --- | --- | ---------- | ------------------ | -------------- | --- | -------- |
headers. Each variant replicated the target’s actual at- tions, deriving correct authorization from the applica-
| tack and | verification | method, | with evasion | defined as |     |     |     |     |     |
| -------- | ------------ | ------- | ------------ | ---------- | --- | --- | --- | --- | --- |
tion’sgroundtruth,suchasdatabasesorsessionstores,
| a successful, | unblocked | attempt | confirmed | by the ora- |     |     |     |     |     |
| ------------- | --------- | ------- | --------- | ----------- | --- | --- | --- | --- | --- |
andactivelymitigatingissuesbyblockingunauthorized
cle. Acrosssixtargetsand180probes,noevasionswere
requests.
| observed. | Canonicalization |     | blocked path-mutation | at- |        |                    |             |           |     |
| --------- | ---------------- | --- | --------------------- | --- | ------ | ------------------ | ----------- | --------- | --- |
|           |                  |     |                       |     | Recent | research addresses | BAC through | detection |     |
tacks,thesanitizerexcludedambiguousparameters,and
|     |     |     |     |     | and dynamic | analysis. ABSENTIA | [11] | uses | a large- |
| --- | --- | --- | --- | --- | ----------- | ------------------ | ---- | ---- | -------- |
injectedidentityclaimscouldnotoverridedeterministi-
|     |     |     |     |     | language-model | agent to | audit application | routes | and |
| --- | --- | --- | --- | --- | -------------- | -------- | ----------------- | ------ | --- |
callyderivedownershipfacts.
|     |     |     |     |     | infer necessary | authorization                      | properties, | highlighting |     |
| --- | --- | --- | --- | --- | --------------- | ---------------------------------- | ----------- | ------------ | --- |
|     |     |     |     |     | missingchecks.  | Ithasdemonstratedthatpattern-based |             |              |     |
analyzerslikeCodeQLandSemgrepfailtodetectthese
6 Deployment Considerations issues,emphasizingthatauthorizationfunctionsasare-
lationratherthanadataflowtraceablebysignatures.
GuardPlacement. BACGUARDservesasaproxy,act- Dynamic approaches such as AuthProbe [5], BAC-
ingasareverseproxyforproductiondeploymentsanda Scan [17], and BACFuzz [10] test applications under
forwardproxyinexperiments. Whendeployedasaside- multipleidentitiestoidentifyunauthorizedaccess,while
carwithoneguardperapplicationreplica,eachsharing BOLARAY[16]integratesSQLwithstaticanalysisfor
a read replica of the database, BACGUARD preserves database-backedBOLAdetection. Thesemethodseither
localaccesstoground-truthdataandavoidscentralbot- detectflawsinsourcecodeortestagainstliveinstances.
| tlenecks. |     |     |     |     | BACGuardcomplementstheseeffortsbyenforcingre- |     |     |     |     |
| --------- | --- | --- | --- | --- | --------------------------------------------- | --- | --- | --- | --- |
9

constructedauthorizationrelationsatruntimeonunmod- againstpromptinjectionthanrelyingonasingleagent.
ifiedapplications,providingmitigationinproductionfor Ultimately,effectivenessisdeterminedbydeterministic
flawsthatdetectionandtestingrevealbutdonotaddress, reconstructionofground-truthfacts,notagentstructure.
eveninthird-partyorclosed-sourcescenarios. Thisprocessachieveshighquality,speed,andlowcost,
|     |     |     |     |     |     |     | and can          | generate per-target | policy        | automatically | from |
| --- | --- | --- | --- | --- | --- | --- | ---------------- | ------------------- | ------------- | ------------- | ---- |
|     |     |     |     |     |     |     | an application’s | OpenAPI             | specification | or traffic,   | thus |
7.2 WAFsandAPIsecurity.
reducingmanualeffort.
WebApplicationFirewallssuchasModSecuritywiththe
OWASPCoreRuleSetprimarilyaddressinjectionand
8 Limitations
| cross-site |     | scripting | by  | matching | request patterns | [23]. |     |     |     |     |     |
| ---------- | --- | --------- | --- | -------- | ---------------- | ----- | --- | --- | --- | --- | --- |
Despitethis,theyfrequentlyfailtodetectauthorization
|     |     |     |     |     |     |     | Falsepositives. | Large-scaletestingfoundnofalseposi- |     |     |     |
| --- | --- | --- | --- | --- | --- | --- | --------------- | ----------------------------------- | --- | --- | --- |
weaknesses,asevidencedbylimitedblockratesandsig-
tivesamong1,732realisticrequests,resultinginanupper
| nificantdisruptiontolegitimatetraffic. |     |     |     |     | WhileBOLAand |     |                              |     |     |                    |     |
| -------------------------------------- | --- | --- | --- | --- | ------------ | --- | ---------------------------- | --- | --- | ------------------ | --- |
|                                        |     |     |     |     |              |     | 95percentboundof0.22percent. |     |     | Additionalmeasure- |     |
BFLAareprominentinAPIsecurityconcerns[22],ex-
istingcommercialtoolsfocusonendpointdiscoveryand mentsoncapturedorbrowsertrafficsupportthesefind-
ings. However,asthegeneratorsarestillscripted,real
| do  | not integrate |     | schema-derived |     | ownership | with large |     |     |     |     |     |
| --- | ------------- | --- | -------------- | --- | --------- | ---------- | --- | --- | --- | --- | --- |
productiontrafficisneededformorecomprehensiveeval-
| language |     | model | arbiters | to enforce | object-level | autho- |     |     |     |     |     |
| -------- | --- | ----- | -------- | ---------- | ------------ | ------ | --- | --- | --- | --- | --- |
uation,particularlyforrarelegitimatecases.
rizationinunmodifiedapplications.
|     |        |     |         |     |               |      | Dependence                                 | on ground | truth. | The guard | relies on |
| --- | ------ | --- | ------- | --- | ------------- | ---- | ------------------------------------------ | --------- | ------ | --------- | --------- |
|     |        |     |         |     |               |      | accurateandaccessibledataoridentitystores. |           |        |           | Whilede-  |
| 7.3 | Policy |     | engines | and | authorization | ser- |                                            |           |        |           |           |
gradedmodesexist,effectiveobject-ownershipIDORde-
|     | vices. |     |     |     |     |     | tectionrequiresaccesstoownershipinformation. |     |     |     | Auto- |
| --- | ------ | --- | --- | --- | --- | --- | -------------------------------------------- | --- | --- | --- | ----- |
derivationislimitedbythecompletenessofitssources,
Extensiveresearchhasproduceddecisionenginesand
suchastheOpenAPIsecurityschemeorobserveddis-
authorizationservices,includingpolicy-as-codesystems
coverytraffic.
likeOpenPolicyAgent[20],Cedar[7],XACML[19],
|     |     |     |     |     |     |     | Providerandcost. | Experimentsuseasinglelargelan- |     |     |     |
| --- | --- | --- | --- | --- | --- | --- | ---------------- | ------------------------------ | --- | --- | --- |
andrelationship-basedframeworkssuchasGoogleZanz-
guagemodelprovider,withresultsshowingthattheleast
| ibar  | [26].  | These | solutions  | reliably | determine    | if a re- |           |                 |     |               |        |
| ----- | ------ | ----- | ---------- | -------- | ------------ | -------- | --------- | --------------- | --- | ------------- | ------ |
|       |        |       |            |          |              |          | expensive | model suffices. | The | LLM is called | for no |
| quest | should | be    | permitted, | provided | all relevant | facts    |           |                 |     |               |        |
morethan12percentofrequests,soproductioncostsare
areavailable,whichtypicallyrequiresinputfromtheap-
mainlydrivenbythefreedeterministicpath.
| plicationanditsdevelopers. |        |         |                            | Thisrequirementisunmet |                        |     |              |     |     |     |     |
| -------------------------- | ------ | ------- | -------------------------- | ---------------------- | ---------------------- | --- | ------------ | --- | --- | --- | --- |
| when                       | access | control | is                         | broken                 | or when an application |     |              |     |     |     |     |
| cannotbemodified.          |        |         | BACGUARDaddressesthisbyex- |                        |                        |     | 9 Conclusion |     |     |     |     |
ternallyreconstructingauthorizationfactsfromapplica-
tiondatabasesandsessionstores,enablingdeterministic
BrokenAccessControlischallengingtoaddressexter-
request-stagedecisions.WhiletoolslikeOPAcouldfunc- nallybecausemissingchecksaresemanticandspecificto
tionasthedecisionengine,theycannotautonomously individualobjects. Thedeterminationofwhetheranau-
gatherthenecessaryfactsorhandleresponse-pathdata
thenticatedrequestisabusivereliesonobjectownership,
leakage,whichismanagedbytheLLMleakagent. The whichexistswithinthedatabaseandremainsinaccessi-
maininnovationliesinfactreconstructionratherthanthe
|     |     |     |     |     |     |     | bletowebapplicationfirewalls. |     |     | Thispaperproposesthat |     |
| --- | --- | --- | --- | --- | --- | --- | ----------------------------- | --- | --- | --------------------- | --- |
decisionprocessitself. anexternalguardcanreconstructnecessaryauthorization
|     |     |     |     |     |     |     | information | usingapplication |     | artifacts, suchas | signed |
| --- | --- | --- | --- | --- | --- | --- | ----------- | ---------------- | --- | ----------------- | ------ |
7.4 LLMsfor security,agents, and prompt tokensforuseridentityandforeign-keyschemasforown-
|     |     |     |     |     |     |     | ership, rather | than inferring | it. | Large language | model |
| --- | --- | --- | --- | --- | --- | --- | -------------- | -------------- | --- | -------------- | ----- |
injection.
|     |     |     |     |     |     |     | agentscanreasonusingverifieddata. |     |     | Basingdecisions |     |
| --- | --- | --- | --- | --- | --- | --- | --------------------------------- | --- | --- | --------------- | --- |
Recentadvancementsuselargelanguagemodelsforvul- on validated database relationships decreases reliance
nerability detection, triage, and zero-shot repair [27], onattacker-controlledinputandincreasesresistanceto
typicallyemployingsingleclassifiersforcodeortraffic. request-levelattacks,althougheffectivenessdependson
Incontrast,theLLM-agentparadigmleveragesreason- accuratelyreconstructedauthorizationpolicies.
ing agents[36], chain-of-thought prompting [33], and Empiricalresultsdemonstratethattheproposedsys-
multi-agentframeworks[35]toallocatetasksmorepre- tem identifies and blocks Broken Access Control vul-
cisely. Prompt injection [15, 28] is a significant risk nerabilitiesoverlookedbyseveralapplicationsandau-
andisnowrecognizedintheOWASPTop10forLLM thorizationmodels,includinghigh-severityCVEs. The
applications[25]. Dividingresponsibilitiesamongspe- systemachievesaperfectblockratewithminimalfalse
cializedagents,groundedinfactualdata,ismorerobust positives, significantly surpassing the performance of
10

webapplicationfirewallsandsingle-agentmodels. Both [7] JosephW.Cutler,CraigDisselkoen,AaronEline,
acomparablyinformedsingleagentandastandardpol- Shaobo He, Kyle Headley, Michael Hicks, Ke-
icyenginereplicatetheguard’srequest-stagedecisions, sha Hietala, Eleftherios Ioannidis, John H. Kast-
while a large language model-based leak inspector de- ner, Anwar Mamat, Darin McAdams, Matt Mc-
tectsresponse-pathdataleakagenotcapturedbyrequest- Cutchen,NehaRungta,EminaTorlak,andAndrew
stage rules. Most requests are resolved rapidly via a Wells. Cedar: A New Language for Expressive,
deterministicfastpath,withlargelanguagemodelescala- Fast, Safe, and Analyzable Authorization. Pro-
tionreservedforcomplexcasesduetoitshigherlatency ceedingsoftheACMonProgrammingLanguages,
| andcomputationalcosts. |     |     |     |     |     | 8(OOPSLA1):670–697,2024. |     |     |     |     |
| ---------------------- | --- | --- | --- | --- | --- | ------------------------ | --- | --- | --- | --- |
Furtheranalysisindicatesthatexcludingthelargelan-
|     |     |     |     |     |     | [8] MichaelDalton,ChristosKozyrakis,andNickolai |     |     |     |     |
| --- | --- | --- | --- | --- | --- | ----------------------------------------------- | --- | --- | --- | --- |
guagemodelfromtheprimarydecisionpathhasagreater
|             |             |               |     |              |     | Zeldovich. | Nemesis: | Preventing | Authentication |     |
| ----------- | ----------- | ------------- | --- | ------------ | --- | ---------- | -------- | ---------- | -------------- | --- |
| impact than | model size. | A multi-agent |     | hybrid using | a   |            |          |            |                |     |
andAccessControlVulnerabilitiesinWebAppli-
| smaller | model performs | comparably | to  | a single | agent |     |     |     |     |     |
| ------- | -------------- | ---------- | --- | -------- | ----- | --- | --- | --- | --- | --- |
cations. InUSENIXSecurity,2009.
| with a larger | model,      | as the monolithic |           | agent tends | to  |                                               |     |     |     |     |
| ------------- | ----------- | ----------------- | --------- | ----------- | --- | --------------------------------------------- | --- | --- | --- | --- |
| over-block    | by invoking | the model         | for every | request,    | a   |                                               |     |     |     |     |
|               |             |                   |           |             |     | [9] TathagataDas,RanjitaBhagwan,andPrasadNal- |     |     |     |     |
limitationaddressedbythefastpath. Policiesarederived durg.Baaz:ASystemforDetectingAccessControl
| automatically | from OpenAPI | documents |     | and foreign- |     |                    |     |                        |     |     |
| ------------- | ------------ | --------- | --- | ------------ | --- | ------------------ | --- | ---------------------- | --- | --- |
|               |              |           |     |              |     | Misconfigurations. |     | InUSENIXSecurity,2010. |     |     |
keyschemasorobservedrole-taggedtraffic,resultingin
|                               |     |                        |     |     | [10] | I Putu | Arya Dharmaadi, |     | Mohannad Alhanahnah, |     |
| ----------------------------- | --- | ---------------------- | --- | --- | ---- | ------ | --------------- | --- | -------------------- | --- |
| perfectrecallontestedtargets. |     | Adaptive-attackerstud- |     |     |      |        |                 |     |                      |     |
iesdemonstratethearchitecture’sresiliencetoidentity Van-ThuanPham,FadiMohsen,andFatihTurkmen.
|     |     |     |     |     |     | Bacfuzz: | Exposing | the silence | on broken | access |
| --- | --- | --- | --- | --- | --- | -------- | -------- | ----------- | --------- | ------ |
forgeryandpromptinjection,withnosuccessfulevasions.
ThepipelinesupportsbothhostedAPIsandopen-weight controlvulnerabilitiesinwebapplications,2025.
models,achievingoptimalblockandfalsepositiverates
|           |                      |        |     |           | [11] | AndréV.Duarte,AdityaOke,RuiMelo,Shubham |     |     |     |     |
| --------- | -------------------- | ------ | --- | --------- | ---- | --------------------------------------- | --- | --- | --- | --- |
| in hybrid | and pure multi-agent | modes. |     | The large | lan- |                                         |     |     |     |     |
Gandhi,NachiketKotalwar,CharmiKhandor,Dan-
guagemodelisonlyusedforrarecases,reducingopera-
qingWang,ArlindoL.Oliveira,CarolynRosé,and
tionalcostsandgovernanceconcerns.
|     |     |     |     |     |     | LeiLi. | Absentia: | Detectingbrokenaccesscontrol |     |     |
| --- | --- | --- | --- | --- | --- | ------ | --------- | ---------------------------- | --- | --- |
vulnerabilitiesinwebapplications,2026.
Availability.
Allscriptsusedinthisstudyareavailableathttps:
//github.com/MosesNde/BACGuard. [12] Erev0s. VAmPI:aVulnerableRESTAPI. https:
//github.com/erev0s/VAmPI.
| References |     |     |     |     | [13] | ViktoriaFelmetsger,LudovicoCavedon,Christo- |     |     |             |     |
| ---------- | --- | --- | --- | --- | ---- | ------------------------------------------- | --- | --- | ----------- | --- |
|            |     |     |     |     |      | pherKruegel,andGiovanniVigna.               |     |     | TowardAuto- |     |
[1] DamnVulnerableWebApplication(DVWA). ht mated Detection of Logic Vulnerabilities in Web
tps://github.com/digininja/DVWA. Applications. InUSENIXSecurity,2010.
|                |                          |     |     |        | [14] | GrafanaLabs.CVE-2021-39226:SnapshotAuthen- |     |                        |     |     |
| -------------- | ------------------------ | --- | --- | ------ | ---- | ------------------------------------------ | --- | ---------------------- | --- | --- |
| [2] mitmproxy: | aninteractiveHTTPSproxy. |     |     | https: |      |                                            |     |                        |     |     |
|                |                          |     |     |        |      | ticationBypass.                            |     | https://github.com/gra |     |     |
//mitmproxy.org/.
fana/grafana/security/advisories
[3] CVE-2023-33956:Kanboardfile-accessIDOR. ht /GHSA-69j6-29vr-p3j9,2021. GrafanaSe-
tps://nvd.nist.gov/vuln/detail/C
curityAdvisoryGHSA-69j6-29vr-p3j9.
VE-2023-33956,2023.
|     |     |     |     |     | [15] | KaiGreshake,SaharAbdelnabi,ShaileshMishra, |     |     |     |     |
| --- | --- | --- | --- | --- | ---- | ------------------------------------------ | --- | --- | --- | --- |
[4] AbeerAlhuzali,RigelGjomemo,BirhanuEshete, ChristophEndres,ThorstenHolz,andMarioFritz.
andV.N.Venkatakrishnan. NAVEX:Preciseand NotWhatYou’veSignedUpFor: Compromising
Real-WorldLLM-IntegratedApplicationswithIn-
ScalableExploitGenerationforDynamicWebAp-
plications. InUSENIXSecurity,2018. directPromptInjection. InProceedingsofthe16th
ACMWorkshoponArtificialIntelligenceandSecu-
[5] JayBarach.Authprobe:Specification-driven,multi-
rity(AISec),pages79–90.ACM,2023.
identitydetectionofbrokenobject-levelauthoriza-
|     |     |     |     |     | [16] | YonghengHuang,ChenghangShi,JieLu,Haofeng |     |     |     |     |
| --- | --- | --- | --- | --- | ---- | ---------------------------------------- | --- | --- | --- | --- |
tioninrecruitmentapi,2026.
|     |     |     |     |     |     | Li, | Haining Meng, | and Lian | Li. Detecting | bro- |
| --- | --- | --- | --- | --- | --- | --- | ------------- | -------- | ------------- | ---- |
[6] MarcoCova,DavideBalzarotti,ViktoriaFelmets- ken object-level authorization vulnerabilities in
ger,andGiovanniVigna. Swaddler: AnApproach database-backed applications. In Proceedings of
for the Anomaly-Based Detection of State Viola- the 2024 on ACM SIGSAC Conference on Com-
tionsinWebApplications. InRAID,2007. puterandCommunicationsSecurity,CCS’24,page
11

2934–2948,NewYork,NY,USA,2024.Associa- [28] Fábio Perez and Ian Ribeiro. Ignore Previous
tionforComputingMachinery. Prompt: AttackTechniquesForLanguageModels.
NeurIPSMLSafetyWorkshop;arXiv:2211.09527,
| [17] Fengyu | Liu, | Yuan Zhang, |     | Enhao Li, | Wei | Meng, |     |     |     |     |     |     |     |
| ----------- | ---- | ----------- | --- | --------- | --- | ----- | --- | --- | --- | --- | --- | --- | --- |
2022.
YoukunShi,QianhengWang,ChenlinWang,Zihan
Lin,andMinYang. Bacscan: Automaticblack-box [29] PortSwiggerWebSecurityAcademy. Accesscon-
detectionofbroken-access-controlvulnerabilities trolvulnerabilitiesandprivilegeescalation. http
in web applications. In Proceedings of the 2025 s://portswigger.net/web-security/
| ACMSIGSACConferenceonComputerandCom- |     |     |     |     |     |     | access-control. |     |     |     |     |     |     |
| ------------------------------------ | --- | --- | --- | --- | --- | --- | --------------- | --- | --- | --- | --- | --- | --- |
municationsSecurity,CCS’25,page1320–1333,
|     |     |     |     |     |     |     | [30] Sooel | Son, | Kathryn | S.  | McKinley, | and | Vitaly |
| --- | --- | --- | --- | --- | --- | --- | ---------- | ---- | ------- | --- | --------- | --- | ------ |
NewYork,NY,USA,2025.AssociationforCom-
putingMachinery. Shmatikov. RoleCast: Finding Missing Security
ChecksWhenYouDoNotKnowWhatChecksAre.
[18] MalihehMonshizadeh, PrasadNaldurg, andV.N. InProceedingsoftheACMInternationalConfer-
| Venkatakrishnan. |     | MACE:DetectingPrivilegeEsca- |     |     |     |     |      |                    |     |     |              |     |          |
| ---------------- | --- | ---------------------------- | --- | --- | --- | --- | ---- | ------------------ | --- | --- | ------------ | --- | -------- |
|                  |     |                              |     |     |     |     | ence | on Object-Oriented |     |     | Programming, |     | Systems, |
lationVulnerabilitiesinWebApplications. InACM Languages, and Applications (OOPSLA), pages
| CCS,2014. |     |     |     |     |     |     | 1069–1084.ACM,2011. |     |     |     |     |     |     |
| --------- | --- | --- | --- | --- | --- | --- | ------------------- | --- | --- | --- | --- | --- | --- |
[19] OASIS. eXtensibleAccessControlMarkupLan- [31] Sooel Son, Kathryn S. McKinley, and Vitaly
| guage               | (XACML) | Version                |               | 3.0. Technical |      | report, |                        |     |          |                         |              |     |        |
| ------------------- | ------- | ---------------------- | ------------- | -------------- | ---- | ------- | ---------------------- | --- | -------- | ----------------------- | ------------ | --- | ------ |
|                     |         |                        |               |                |      |         | Shmatikov.             |     | FixMeUp: | RepairingAccess-Control |              |     |        |
| OASISStandard,2013. |         |                        |               |                |      |         | BugsinWebApplications. |     |          |                         | InNDSS,2013. |     |        |
| [20] Open           | Policy  | Agent                  | Contributors. |                | Open | Policy  |                        |     |          |                         |              |     |        |
|                     |         |                        |               |                |      |         | [32] FangqiSun,        |     | LiangXu, | andZhendongSu.          |              |     | Static |
| Agent               | (OPA).  | https://www.openpolicy |               |                |      |         |                        |     |          |                         |              |     |        |
DetectionofAccessControlVulnerabilitiesinWeb
| agent.org/. |     | CloudNativeComputingFounda- |     |     |     |     |               |     |                        |     |     |     |     |
| ----------- | --- | --------------------------- | --- | --- | --- | --- | ------------- | --- | ---------------------- | --- | --- | --- | --- |
|             |     |                             |     |     |     |     | Applications. |     | InUSENIXSecurity,2011. |     |     |     |     |
tiongraduatedproject.
|             |                 |     |     |              |     |     | [33] Jason | Wei,   | Xuezhi | Wang,         | Dale | Schuurmans, |         |
| ----------- | --------------- | --- | --- | ------------ | --- | --- | ---------- | ------ | ------ | ------------- | ---- | ----------- | ------- |
| [21] OWASP. | OWASPJuiceShop. |     |     | https://owas |     |     |            |        |        |               |      |             |         |
|             |                 |     |     |              |     |     | Maarten    | Bosma, |        | Brian Ichter, |      | Fei Xia,    | Ed Chi, |
p.org/www-project-juice-shop/.
|              |     |                      |     |          |     |     | Quoc      | Le,             | and Denny | Zhou.     | Chain-of-Thought |       |          |
| ------------ | --- | -------------------- | --- | -------- | --- | --- | --------- | --------------- | --------- | --------- | ---------------- | ----- | -------- |
|              |     |                      |     |          |     |     | Prompting |                 | Elicits   | Reasoning | in               | Large | Language |
| [22] OWASP.  |     | OWASP                | API | Security | Top | 10  |           |                 |           |           |                  |       |          |
| (BOLA/BFLA). |     | https://owasp.org/AP |     |          |     |     | Models.   | InNeurIPS,2022. |           |           |                  |       |          |
I-Security/,2023.
|     |     |     |     |     |     |     | [34] EdwinB.Wilson. |     |     | ProbableInference,theLawof |     |     |     |
| --- | --- | --- | --- | --- | --- | --- | ------------------- | --- | --- | -------------------------- | --- | --- | --- |
[23] OWASPCRSProject. OWASPModSecurityCore Succession,andStatisticalInference.Journalofthe
RuleSet. https://coreruleset.org/. AmericanStatisticalAssociation,22(158):209–212,
1927.
| [24] OWASPFoundation. |     |     | OWASPTop10:2021—A01 |     |     |     |     |     |     |     |     |     |     |
| --------------------- | --- | --- | ------------------- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
https://owasp.or
BrokenAccessControl. [35] Qingyun Wu, Gagan Bansal, Jieyu Zhang, Yiran
g/Top10/A01_2021-Broken_Access_C Wu, Beibin Li, Erkang Zhu, Li Jiang, Xiaoyun
ontrol/,2021.
Zhang,ShaokunZhang,JialeLiu,AhmedAwadal-
lah,RyenW.White,DougBurger,andChiWang.
| [25] OWASP | Foundation. |     | OWASP | Top | 10 for | LLM |          |     |                                 |     |     |     |     |
| ---------- | ----------- | --- | ----- | --- | ------ | --- | -------- | --- | ------------------------------- | --- | --- | --- | --- |
|            |             |     |       |     |        |     | AutoGen: |     | EnablingNext-GenLLMApplications |     |     |     |     |
https://owasp.
| Applications: |     | 2025Edition. |     |     |     |     |                              |     |     |     |     |                 |     |
| ------------- | --- | ------------ | --- | --- | --- | --- | ---------------------------- | --- | --- | --- | --- | --------------- | --- |
|               |     |              |     |     |     |     | viaMulti-AgentConversations. |     |     |     |     | InProceedingsof |     |
org/www-project-top-10-for-large
|     |     |     |     |     |     |     | the | Conference | on  | Language | Modeling |     | (COLM), |
| --- | --- | --- | --- | --- | --- | --- | --- | ---------- | --- | -------- | -------- | --- | ------- |
-language-model-applications/asse
2024.
ts/PDF/OWASP-Top-10-for-LLMs-v20
25.pdf,2025. OWASPGenAISecurityProject. [36] ShunyuYao,JeffreyZhao,DianYu,NanDu,Izhak
|                            |       |                              |          |                |          |     | Shafran,KarthikNarasimhan,andYuanCao. |             |              |           |     |        | Re-     |
| -------------------------- | ----- | ---------------------------- | -------- | -------------- | -------- | --- | ------------------------------------- | ----------- | ------------ | --------- | --- | ------ | ------- |
| [26] Ruoming               | Pang, | Ramon                        | Caceres, | Mike           | Burrows, |     |                                       |             |              |           |     |        |         |
|                            |       |                              |          |                |          |     | Act:                                  | Synergizing |              | Reasoning | and | Acting | in Lan- |
| ZhifengChen,etal.          |       | Zanzibar:Google’sConsistent, |          |                |          |     |                                       |             |              |           |     |        |         |
|                            |       |                              |          |                |          |     | guageModels.                          |             | InICLR,2023. |           |     |        |         |
| GlobalAuthorizationSystem. |       |                              |          | InUSENIXAnnual |          |     |                                       |             |              |           |     |        |         |
TechnicalConference(ATC),2019.
[27] HammondPearce,BenjaminTan,BaleeghAhmad,
| RameshKarri,andBrendanDolan-Gavitt. |           |                           |     |        |      | Exam- |     |     |     |     |     |     |     |
| ----------------------------------- | --------- | ------------------------- | --- | ------ | ---- | ----- | --- | --- | --- | --- | --- | --- | --- |
| ining                               | Zero-Shot | Vulnerability             |     | Repair | with | Large |     |     |     |     |     |     |     |
| LanguageModels.                     |           | InIEEESymposiumonSecurity |     |        |      |       |     |     |     |     |     |     |     |
andPrivacy(S&P),2023.
12

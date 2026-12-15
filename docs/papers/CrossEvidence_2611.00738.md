> 원본: CrossEvidence_2611.00738.pdf, 변환: markitdown, 2026-12-13

Highlights
Cross-EvidenceAuthorizationStateLearningforRuntimeDetectionofBrokenObject-Level
AuthorizationinBlack-BoxWebApplications
SiqiLin,QianhengCheng,YipingMao
• Across-evidencemodellearnsobject-levelauthorizationstatesfromruntimetraffic.
• Independentevidenceconfirmationreducesauthorization-statepoisoning.
• Contamination-gatedupdatessupportrollback,revocation,andexpiration.
• Action-specificrelationsimproveruntimedetectionofBOLAattacks. 6202
tcO
13
]RC.sc[
1v83700.1162:viXra

Cross-Evidence Authorization State Learning for Runtime
Detection of Broken Object-Level Authorization in Black-Box Web
Applications
SiqiLina,b,∗, QianhengChengc and YipingMaod
aXiamenMoefireTechnologyCo.,Ltd.,Xiamen,361000,Fujian,China
bSchoolofZhongXinInternationalEngineering,ShenyangJianzhuUniversity,Shenyang,110168,Liaoning,China
cSchoolofInformationEngineering,ChangjiUniversity,Changji,831100,Xinjiang,China
dDigitalTechnologySchoolofSias,SiasUniversity,Xinzheng,451150,Henan,China
ARTICLE INFO ABSTRACT
Keywords: Brokenobject-levelauthorization(BOLA)remainsdifficulttodetectinblack-boxWebappli-
Brokenobject-levelauthorization cationsbecauseexternalruntimemonitorsgenerallylackaccesstosourcecode,authorization
Authorizationrelationlearning policies, and object-ownership records. This paper proposes a cross-evidence authorization-
Webapplicationsecurity statelearningmethodthatreconstructssubject–resource–object–actionrelationsfromrequest–
Runtimemonitoring response transactions. The method represents authorization relations with confidence-aware
Learningpoisoning states,aggregatespositiveandnegativeevidencewhileaccountingforprovenanceindependence,
Black-boxdetection andappliescontamination-gatedpromotion,evidencequarantineandrollback,expiration,and
revocation.APythonprototypeisevaluatedusingadeterministicsyntheticbenchmarkcom-
prising64,400requestsacrossfiveindependentrandomseeds.Inthisbenchmark,theproposed
methodachieves100.00%recall,anF1-scoreof56.63%,andafalse-positiverateof33.65%,
whilethemeasuredunauthorized-relationpollutionrateis0.00%.Ablationexperimentsshow
thatremovingprovenanceindependenceorevidencequarantineincreasesthepollutionrateto
100.00%.Theexperimentsprovideaninitialevaluationundercontrolledsyntheticconditions.
1. Introduction
1.1. Backgroundandmotivation
Modern Web applications and application programming interfaces (APIs) expose business resources through
explicit object identifiers, such as user identifiers, contract numbers, order identifiers, document identifiers, device
identifiers, and universally unique identifiers. These identifiers are commonly transmitted in URI path segments,
queryparameters,formfields,orstructuredrequestbodies.Althoughthisresource-orienteddesignfacilitatesinterface
compositionandserviceintegration,italsocreatesapersistentsecurityriskwhentheserverfailstoverifywhetheran
authenticatedrequesterisauthorizedtoperformtherequestedoperationonthereferencedobject.
The Open Worldwide Application Security Project (OWASP) defines this weakness as Broken Object Level
Authorization(BOLA)andranksitasthefirstriskintheOWASPAPISecurityTop10(OWASPFoundation,2023).
A BOLA vulnerability may allow an authenticated attacker to read, modify, delete, export, or otherwise operate on
resourcesforwhichtherequesterlackstherequiredauthorization,merelybymanipulatinganobjectidentifierinan
otherwise legitimate request. Unlike injection attacks or malformed protocol messages, BOLA requests frequently
containvalidauthenticationcredentials,supportedHTTPmethods,syntacticallycorrectparameters,andstructurally
normalpayloads.Consequently,thedecisivesecurityquestionisnotwhetherarequestisauthenticatedorsyntactically
anomalous,butwhetheraparticularsubjectisauthorizedtoperformaparticularactiononaparticularobjectatthe
timeoftherequest.
Conventional access-control models express authorization through roles, attributes, relationships, or usage-
control conditions (Sandhu, Coyne, Feinstein and Youman, 1996; Hu, Ferraiolo, Kuhn, Schnitzer, Sandlin, Miller
and Scarfone, 2014; Fong, 2011; Park and Sandhu, 2004). These models normally operate within the protected
applicationandassumeaccesstotrustedpolicies,attributes,ownershiprelations,ororganizationaldata.Anexternal
∗Correspondingauthor
lsq@moefire.net(S.Lin);3122056505@qq.com(Q.Cheng);2539273248@qq.com(Y.Mao)
ORCID(s):0009-0006-2510-9784(S.Lin);0009-0006-8649-4751(Q.Cheng);0009-0000-6455-0413(Y.Mao)
Siqi Lin et al.: Preprintsubmittedtoarxiv Page1of57

Cross-Evidence Authorization State Learning
runtime protection component operates under substantially different conditions: it may observe request–response
transactionsbuthavenoaccesstoapplicationsourcecode,databaseownershiprecords,policyengines,orcomplete
business authorization configurations. This situation is common in legacy applications, third-party systems, rapidly
evolvingAPIenvironments,andmulti-servicedeploymentsinwhichauthorizationlogicisdistributedacrossseveral
enforcementpoints.
Priorworkintroducedanon-intrusivetrafficanalysisframeworkthatusesrequest–responsecorrelationtoorganize
heterogeneousruntimeevidenceandsupportexplainableauthorization-riskdecisionswithoutmodifyingapplication
code(Lin,Luo,Zhu,WangandQiu,2026).Itsbinaryobject-evidencerepresentation,however,cannotfullyexpress
evidenceconfidence,sourceindependence,operation-specificauthorization,orchangesinauthorizationovertime.A
morereliableruntimemechanismmustthereforeinferauthorizationstatesfrommultipleobservableevidencesources
whilepreservinguncertaintyandpreventinguntrustedtransactionsfromcontaminatingsubsequentdecisions.
1.2. Researchgapandapproach
Existingapproacheshavefourprincipallimitationsinthetargetblack-boxruntimesetting.First,activeblack-box
testingdoesnotmaintainpersistentauthorizationstatesduringordinaryruntimetraffic.Second,asuccessfulresponse
cannotserveasindependentauthorizationevidencewhentheprotectedapplicationmayitselfcontaintheauthorization
defectbeingdetected.Third,externaltrafficmonitorslackthetrustedpolicies,attributes,andownershipinformation
assumedbyconventionalaccess-controlmodels.Fourth,authorizationrelationsmaychangebecauseofobjecttransfer,
permissionrevocation,temporary-accessexpiration,orevolvingapplicationbehavior.
Thisstudythereforeaddressesthefollowingproblem:givenastreamofrequest–responsetransactionsfromaWeb
applicationwhosesourcecode,internalauthorizationpolicy,anddatabaseownershiprelationsareunavailable,how
can an external runtime component learn and maintain reliable subject–resource–object–action authorization states
whileresistingevidencecontaminationandadaptingtoauthorizationchanges?
Toaddressthisproblem,weproposeacross-evidenceauthorizationstatelearningmethod.Themethodmaintains
action-specificauthorizationrelationsfromrequest–responsetransactions,distinguishesprovisionalandconfirmedev-
idence,constrainsevidenceindependence,suspendsstatepromotionwhenincomingtransactionstriggercontamination
indicators,andsupportsrollback,revocation,expiration,andtemporalconfidencedecay.
Themethodoperatesatareverseproxy,APIgateway,ingresscontroller,oranequivalentobservationpointafter
TLStermination.Itdoesnotreplaceapplication-sideauthorization.Instead,itconstructsapartialruntimeauthorization
viewforexternalBOLAdetectionandexplainablesecuritydecisions.
1.3. Contributions
Themaincontributionsofthisworkareasfollows:
1. Weformulatetraffic-sideobject-levelauthorizationasadynamicsubject–resource–object–actionrelationwith
explicit confidence, lifecycle state, provenance, and temporal validity. The formulation distinguishes object
visibilityfrompermissiontoperformstate-changingoperations.
2. Weproposeacross-evidenceauthorizationconfirmationmechanismthatevaluatesevidencecredibility,polarity,
freshness, and independence. The mechanism prevents a single successful response or correlated observation
fromservingasself-validatingauthorizationevidence.
3. Weimplementthemethodasanon-intrusiveruntimecomponentandevaluateitintermsofauthorization-state
accuracy, BOLA detection performance, cold-start behavior, contamination resistance, authorization-change
responsiveness,cross-applicationapplicability,andruntimeoverhead.
2. Backgroundandrelatedwork
2.1. Object-levelauthorizationandaccess-controlmodels
Authentication establishes the identity associated with a request, whereas authorization determines whether the
identifiedsubjectmayperformaspecifiedactiononaprotectedresource.BOLAoccurswhenanapplicationaccepts
a client-controlled object identifier but fails to enforce the corresponding subject–object authorization constraint
(OWASPFoundation,2023).
Object-levelauthorizationmaydependonownership,organizationalmembership,delegation,resourcehierarchy,
object status, operation type, or environmental conditions. Permission to read an object does not necessarily imply
permissiontomodify,delete,export,orapproveit.
Siqi Lin et al.: Preprintsubmittedtoarxiv Page 2 of 57

Cross-Evidence Authorization State Learning
RBACassociatespermissionswithorganizationalroles(Sandhuetal.,1996),whereasABACevaluatessubject,
object,operation,andenvironmentalattributes(Huetal.,2014).ReBACrepresentsauthorizationthroughrelationships
amongusersandresources(Fong,2011),andUCONsupportscontinuousdecisionsandmutablecontextualconditions
(ParkandSandhu,2004).
These models assume that the authorization mechanism can access trusted roles, attributes, relationships, or
policies. A traffic-side learner observes only a partial projection of authorization-relevant state through requests,
responses,objectreferences,andtemporalsequences.Itmustthereforepreserveuncertainty,provenance,andtemporal
validityratherthanconverteveryobservationintoanauthoritativepolicyrule.
2.2. Black-boxWebandAPIsecuritytesting
Black-boxscannersinteractwithWebapplicationsthroughexternallyvisibleinterfacesandavoidlanguage-specific
source-coderequirements.Previousevaluationsshowedthatautomatedscannerscanidentifyseveralclassesofinput-
validation vulnerabilities but remain limited in maintaining authenticated state, traversing complex workflows, and
detectingapplication-specificlogicflaws(Bau,Bursztein,GuptaandMitchell,2010;Doupé,CovaandVigna,2010).
Stateful API testing improves workflow coverage by modeling dependencies among operations. RESTler infers
producer–consumerdependenciesfromAPIspecificationsandgeneratesstatefulrequestsequences(Atlidakis,Gode-
froid and Polishchuk, 2019). RESTest similarly derives valid and invalid test cases from OpenAPI descriptions and
parameterconstraints(Martin-Lopez,SeguraandRuiz-Cortés,2021).
These techniques primarily support active vulnerability discovery. They require generated test traffic and often
dependonanAPIspecification.Theydonotcontinuouslymaintainauthorizationstatesfromnaturallyoccurringrun-
timetransactions.Comparativeevaluationsalsoreportunresolvedchallengesinauthenticationhandling,semantically
constrainedinputgeneration,deep-stateexploration,andinter-operationdependencysatisfaction(ZhangandArcuri,
2023).
2.3. Runtimeandauthorization-specificanalysis
Runtimemonitoringtechniquesdemonstratethatapplication-logicviolationsrequirestatefulcontextualanalysis.
Swaddler learns relationships among internal application-state variables and identifies executions that violate the
learnedmodel(Cova, Balzarotti,FelmetsgerandVigna,2007). Felmetsgeretal. inferlikelyinvariantsfromnormal
executionstoidentifylogicvulnerabilitiesthatcannotberepresentedthroughgenericattacksignatures(Felmetsger,
Cavedon,KruegelandVigna,2010).
These approaches generally rely on internal program state, instrumented traces, or execution-level observations.
A traffic-side component has less semantic visibility and must infer authorization evidence from protocol-visible
identifiers,operationsemantics,businessoutcomes,andhistoricaltransactions.
Authorization-specificmethodsprovidemoredirectevidence.AuthScopeidentifiesauthorization-relatedprotocol
fields, substitutes their values, and compares responses across controlled executions (Zuo, Zhao and Lin, 2017).
BolaRay combines static program analysis and database-relation analysis to infer object-level authorization models
in database-backed applications (Huang, Shi, Lu, Li, Meng and Li, 2024). Formal specification-driven methods
can also transform OpenAPI descriptions into executable or analyzable models for detecting BOLA-related events
(SantosFilho,RodríguezandFeitosa,2025).
Thesemethodsprovidestrongresultsundertheirrespectiveassumptions,butrequireactiverequestmanipulation,
internal program or database visibility, or accurate API specifications. They are not designed to maintain persistent
authorizationstatesfrompassiveruntimetraffic.
2.4. Summaryandresearchpositioning
A distinct challenge of online authorization learning is that observed transactions can modify the state used for
futuredecisions.Ifeverysuccessfulresponseistreatedaspositiveevidence,asuccessfulunauthorizedrequestmay
contaminate the learned state. Public search results, aggregated collections, and repeated correlated observations
maycreatesimilarcontamination.Previouslyvalidevidencemayalsobecomestaleafterobjecttransfer,permission
revocation,ortemporary-accessexpiration.
The proposed method differs from existing approaches in five respects. It operates on passive or proxy-side
request–response transactions, maintains persistent action-specific authorization states, separates provisional from
confirmedevidence,constrainsevidenceindependence,andsupportscontaminationcontrolandauthorizationlifecycle
management.
Table1summarizesthemaindifferencesbetweenrepresentativeapproaches.
Siqi Lin et al.: Preprintsubmittedtoarxiv Page 3 of 57

|     |     |     | Cross-Evidence |     | Authorization | State Learning |     |     |     |
| --- | --- | --- | -------------- | --- | ------------- | -------------- | --- | --- | --- |
Table 1
Comparison of representative approaches to Web and API authorization analysis. Paired values indicate internal visibility
/ active request generation and action-specific relation support / contamination control, respectively.
Approach Visibility/probing Persistentstate Actionspecificity/ Operatingcontext
contamination
| Genericblack-box |     | No/Yes | No  |     | No/No |     | Securitytesting |     |     |
| ---------------- | --- | ------ | --- | --- | ----- | --- | --------------- | --- | --- |
scanners(Bauetal.,
2010;Doupéetal.,
2010)
StatefulAPIfuzzers No/Yes No Limited/No Specification-basedAPItesting
(Atlidakisetal.,2019;
Martin-Lopezetal.,
2021)
Internalruntime Yes/No Behavioralstate No/Not Instrumentedapplications
| monitoring(Cova |     |     |     |     | authorization-specific |     |     |     |     |
| --------------- | --- | --- | --- | --- | ---------------------- | --- | --- | --- | --- |
etal.,2007;Felmetsger
etal.,2010)
Differential No/Yes Limited Limited/No Controlledclienttesting
authorizationtesting
(Zuoetal.,2017)
| Database-awareBOLA   |     | Yes/No | Inferred      |     | Yes/Not                   |     | Staticanalysis |     |     |
| -------------------- | --- | ------ | ------------- | --- | ------------------------- | --- | -------------- | --- | --- |
| analysis(Huangetal., |     |        | authorization |     | traffic-learning-oriented |     |                |     |     |
| 2024)                |     |        | model         |     |                           |     |                |     |     |
OpenAPIformal Specificationrequired Formalexecution Partially/Limited Logandmodelanalysis
| modeling(SantosFilho |     | /No | state |     |     |     |     |     |     |
| -------------------- | --- | --- | ----- | --- | --- | --- | --- | --- | --- |
etal.,2025)
Proposedmethod No/No Yes Yes/Yes Passiveorproxy-sideruntimemonitoring
3. Systemmodelandproblemformulation
3.1. Observationanddeploymentmodel
TheproposedmethodoperatesasanexternalruntimecomponentbetweenWebclientsandaprotectedapplication
or API service. The component observes application-layer requests and responses at a reverse proxy, API gateway,
ingress controller, or an equivalent traffic observation point. It does not require modifications to the protected
application’ssourcecode,databaseschema,orinternalauthorizationlogic.
Let𝑄 denotethe𝑖thHTTPrequestand𝑃 denoteitscorrespondingresponse.Therequestisobservedattime𝑡𝑞,
<!-- 변환 깨짐: 원본 p.4 수식 1의 기호와 첨자가 표로 분리됨. 원본 참조 -->
|     | 𝑖   |     |     | 𝑖   |     |     |     |     |     |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
andthecorrespondingresponseisobservedattime𝑡𝑝.Aftertheresponseisreturned,thecomponentcorrelates𝑄 𝑖
and
|     |     |     |     | 𝑖   |     |     |     |     | 𝑖   |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
𝑃 intoatransaction
𝑖
|     | ⟨                     |         | ⟩     |     |     |     |     |     |     |
| --- | --------------------- | ------- | ----- | --- | --- | --- | --- | --- | --- |
| 𝑇   | = 𝜂,𝑢,𝑒,,𝑎,𝑦,𝑡𝑞,𝑡𝑝,𝜅 |         |       | ,   |     |     |     |     | (1) |
|     | 𝑖 𝑖 𝑖                 | 𝑖 𝑖 𝑖 𝑖 | 𝑖 𝑖 𝑖 |     |     |     |     |     |     |
where 𝜂 is the tenant or application context, 𝑢 is the observed access subject, 𝑒 is the normalized endpoint,
|     | 𝑖   |     |     |     | 𝑖   |     | 𝑖   |     |     |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
 isthesetofcandidateobjectreferences,𝑎 istherequestedaction,𝑦 istheobservedresponseoutcome,𝑡𝑞 isthe
| 𝑖   |     |     |     | 𝑖   |     | 𝑖   |     |     |     |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
𝑖
request-arrivaltime,𝑡𝑝istheresponse-observationtime,and𝜅 ∈[0,1]istherequest–responsecorrelationconfidence.
|     |     | 𝑖   |     |     |     | 𝑖   |     |     |     |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
Thecandidateobjectsetisdefinedas
{⟨ ⟩}𝑚
|    | = 𝑟 ,𝑜 | 𝑖 , |     |     |     |     |     |     | (2) |
| --- | ------ | --- | --- | --- | --- | --- | --- | --- | --- |
|     | 𝑖 𝑖𝑗   | 𝑖𝑗  |     |     |     |     |     |     |     |
𝑗=1
where𝑟 istheresourcetype,𝑜 isthecorrespondingobjectidentifier,and𝑚 isthenumberofcandidateobject
|     | 𝑖𝑗  |     | 𝑖𝑗  |     |     |     | 𝑖   |     |     |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
referencesextractedfromtransaction𝑇.
𝑖
Theresponseoutcome𝑦 containsbothprotocol-levelandapplication-levelinformationwhenavailable.Protocol-
𝑖
level information includes the HTTP status code and response headers, whereas application-level information may
include a business success indicator, an application-specific result code, and a structured response summary. A
successfulprotocolresponseisnotassumedtoprovethatthecorrespondingoperationwasauthorized.
For inline deployments, the decision for is made before the request is forwarded. It therefore uses only the
𝑄
𝑖
current request context and authorization evidence established by earlier transactions. If the request is forwarded,
is subsequently observed and used to update the state for future requests. The response to the current request
𝑃 𝑖
cannotretrospectivelyalterthedecisionalreadymadeforthatrequest.Thistemporalseparationpreventsthecurrent
transactionfromvalidatingitself.
In passive deployments, the same transaction model can be constructed from mirrored traffic, gateway logs, or
requesttraces.Passivedeploymentsupportsstatelearning,auditing,andretrospectiveanalysisbutdoesnotperform
| Siqi Lin | et al.: Preprintsubmittedtoarxiv |     |     |     |     |     |     | Page | 4 of 57 |
| -------- | -------------------------------- | --- | --- | --- | --- | --- | --- | ---- | ------- |

|     |     |     | Cross-Evidence | Authorization | State Learning |     |     |
| --- | --- | --- | -------------- | ------------- | -------------- | --- | --- |
Table 2
| Principal notation | used                                          | in the system | and authorization-state | models. |     |     |     |
| ------------------ | --------------------------------------------- | ------------- | ----------------------- | ------- | --- | --- | --- |
| Symbol             | Meaning                                       |               |                         |         |     |     |     |
| 𝑄,𝑃                | The𝑖thHTTPrequestanditscorrespondingresponse. |               |                         |         |     |     |     |
𝑖 𝑖
𝑇 Thecorrelatedtransactionformedfrom𝑄 and𝑃 aftertheresponseisobserved.
| 𝑖   |     |     |     | 𝑖   | 𝑖   |     |     |
| --- | --- | --- | --- | --- | --- | --- | --- |
𝜂,𝑢,𝑒 Tenantorapplicationcontext,observedaccesssubject,andnormalizedendpoint,respectively.
 Setofcandidateobjectreferencesextractedfromtransaction𝑇;eachreferencecontainsaresourcetype
| 𝑖   |     |     |     |     | 𝑖   |     |     |
| --- | --- | --- | --- | --- | --- | --- | --- |
andanobjectidentifier.
𝑟,𝑜,𝑎 Resourcetype,business-objectidentifier,andrequestedactionclass,respectively.
𝑦 Observedresponseoutcome,includingavailableprotocol-levelandapplication-levelresultinformation.
𝑡𝑞,𝑡𝑝 𝑖
Request-arrivaltimeandresponse-observationtimeoftransaction𝑇,respectively. 𝑖
𝑖 𝑖
𝜅 𝑖 Request–responsecorrelationconfidencefortransaction𝑇,where𝜅 𝑖 𝑖 ∈[0,1].
 Setofcompletetransactionswhoseresponseshavebeenobservednolaterthantime𝑡.
≤𝑡
 Historicalrequestandtransactioncontextavailablebeforetime𝑡foronlineauthorization-riskdecisions.
𝑡
 Authorization-relevantevidenceadmittedtothelearningprocessuptotime𝑡.
𝑡
 Authorization-statemappingmaintainedbytheruntimecomponentattime𝑡.
𝑡
𝑠,𝑐 Lifecyclestateandconfidencevalueofanauthorizationrelation,where𝑐∈[0,1].
Π,𝜏 Evidenceprovenanceandtimeofthemostrecentrelationupdate,respectively.
| 𝑑   | Object-levelauthorization-riskdecisionproducedforrequest𝑄. |     |     |     |     |     |     |
| --- | ---------------------------------------------------------- | --- | --- | --- | --- | --- | --- |
| 𝑖   |                                                            |     |     |     | 𝑖   |     |     |
𝐾 Authorization-relationkeyconsistingoftenant,subject,resource,object,andaction.
| 𝜀 𝑘 | The𝑘thauthorization-evidenceitem. |     |     |     |     |     |     |
| --- | --------------------------------- | --- | --- | --- | --- | --- | --- |
𝑐+,𝑐−
Positiveandnegativeevidencesupportassociatedwithanauthorizationrelation.
| 𝜋   | Provenancedescriptorofevidenceitem𝜀 |     |     | .   |     |     |     |
| --- | ----------------------------------- | --- | --- | --- | --- | --- | --- |
| 𝑘   |                                     |     |     | 𝑘   |     |     |     |
 Setofobject-levelauthorization-relationkeysextractedfromrequest𝑄.
𝑖 𝑖
𝜌(𝐾),𝜌 Riskvalueofrelationkey𝐾 andaggregatedobject-levelriskofrequest𝑄,respectively.
𝑖 𝑖 𝑖
Δ Setofauthorization-evidenceitemsextractedfromtransaction𝑇.
𝑖 𝑖
| 𝑏   | Positive-evidencepromotion-gateresultforevidenceitem𝜀 |     |     |     | .   |     |     |
| --- | ----------------------------------------------------- | --- | --- | --- | --- | --- | --- |
| 𝑘   |                                                       |     |     |     | 𝑘   |     |     |
𝑣(𝐾) Monotonicallyincreasingversionnumberofrelationrecord𝐾 attime𝑡.
𝑡
| 𝜃 ,𝜃 | Decisionthresholdsforreviewandblocking. |     |     |     |     |     |     |
| ---- | --------------------------------------- | --- | --- | --- | --- | --- | --- |
review block
𝐡 𝑘 ,𝜒 𝑘 Contamination-indicatorvectorandaggregatecontaminationscoreofevidenceitem𝜀 𝑘 .
| 𝐻 𝑘 | Quarantinerecordassociatedwithaheldevidenceitem. |     |     |     |     |     |     |
| --- | ------------------------------------------------ | --- | --- | --- | --- | --- | --- |
𝑅(𝐾) Indicatorofanactivetrustedrevocationrecordforrelationkey𝐾.
𝑡
(𝐺) Setofauthorizationrelationswhoseevidencedependsonprovenancegroup𝐺.
| 𝑉 ,𝑈 | Object-levelrevocationandreauthorizationevents,respectively. |     |     |     |     |     |     |
| ---- | ------------------------------------------------------------ | --- | --- | --- | --- | --- | --- |
𝓁 𝓁
Δ (𝐾) Maximumconfiguredevidencelifetimeofauthorizationrelation𝐾.
life
inlineenforcement.Inbothdeploymentmodes,application-layervisibilityisrequiredforcompleteextractionofobject
identifiersandbusinessoutcomes.Whenplaintextapplication-layercontentisunavailableattheobservationpoint,the
methodcanprocessonlythemetadataexposedbytheavailabletrafficorlogginginterface.
3.2. Entitiesandnotation
Table2summarizestheprincipalentitiesandsymbolsusedthroughoutthepaper.
The subject identifier 𝑢 should be stable within the observation period and sufficiently precise to distinguish
differentauthenticatedsubjects.Whenonlyalow-confidencetemporaryidentifierisavailable,theresultingtransactions
maycontributetoanomalyanalysisbutshouldnotindependentlyestablishhigh-confidenceauthorizationrelations.
The endpoint identifier 𝑒 combines the HTTP method with a normalized URI path. Dynamic path segments,
including numeric identifiers, UUIDs, and application-generated tokens, are replaced with placeholders. Resource
type𝑟representsthesemanticclassofanobjectratherthanasingleendpoint.Consequently,severalendpointsmay
refertothesameresourcetypeevenwhentheyusedifferentpathsorparameternames.
Thecandidate-objectset maycontainzero,one,ormultipleobjectreferences.Eachreferenceisrepresentedby
𝑖
aresource–objectpair 𝑟 ,𝑜 .Atransactionmayreferencemultipleobjectsinbatchoperationsornestedstructured
|     |     | ⟨ 𝑖𝑗 𝑖𝑗⟩ |     |     |     |     |     |
| --- | --- | -------- | --- | --- | --- | --- | --- |
payloads. Candidate references are not immediately treated as authorization evidence; they must first be evaluated
accordingtotheirextractionsource,transactioncontext,andevidenceadmissibility.
3.3. Runtimeauthorizationrelation
Theruntimeauthorizationstateforatenant,subject,resource,object,andactionisrepresentedas
|  (𝜂,𝑢,𝑟,𝑜,𝑎)=⟨ |                               | 𝑠,𝑐,Π,𝜏 | ,   |     |     |      | (3)     |
| --------------- | ----------------------------- | ------- | --- | --- | --- | ---- | ------- |
| 𝑡               |                               |         | ⟩   |     |     |      |         |
| Siqi Lin et     | al.: Preprintsubmittedtoarxiv |         |     |     |     | Page | 5 of 57 |

Cross-Evidence Authorization State Learning
where𝑠isthelifecyclestate,𝑐istheconfidencevalue,Πcontainstheprovenanceofthesupportingorcontradicting
evidence,and𝜏 isthemostrecentupdatetime.
Theauthorizationkeycontainsanexplicitactiondimension.Thefollowingrelationsarethereforedistinct:
(𝜂,𝑢,𝑟,𝑜,read)≠(𝜂,𝑢,𝑟,𝑜,delete). (4)
𝑡 𝑡
Thisseparationisnecessarybecauseobservingorreadinganobjectdoesnotimplyauthorizationtomodify,delete,
export,orapproveit.Whenanoperationcannotbemappedreliablytoapredefinedactionclass,itisassignedtoan
application-specificorgenericotherclassratherthanbeingmergedwithamorepermissiveoperation.
Thelifecyclestatebelongstotheset
 ={Unknown,Candidate,Confirmed,Conflicted,Revoked,Expired}. (5)
An Unknown relation has no sufficient admissible evidence. A Candidate relation is supported by provisional
positiveevidencebuthasnotsatisfiedtheconfirmationrequirements.AConfirmedrelationissupportedbysufficiently
credibleandindependentpositiveevidence.AConflicted relationcontainsmateriallyinconsistentevidence,suchas
positive observations contradicted by reliable negative evidence or evidence whose provenance indicates possible
contamination.ARevoked relationhasbeeninvalidatedbyanexplicittrustedrevocationsignalorsufficientlystrong
object-level negative evidence. An Expired relation has lost temporal validity because its supporting evidence has
exceededtheconfiguredlifetime.
Thesestatesrepresenttheexternalcomponent’scurrentevidence-basedviewratherthantheauthoritativepolicy
oftheprotectedapplication.Inparticular,anUnknownstatedoesnotbyitselfprovethatanoperationisunauthorized,
and a Confirmed state does not represent permanent permission. A relation may subsequently become Conflicted,
Revoked,orExpiredwhencontradictoryevidence,trustedobject-levelrevocationinformation,ortemporalinvalidation
isobserved.
TheprovenancecomponentΠrecordsinformationrequiredtoevaluateevidencedependenceandsupportlaterstate
correction.Itmayincludetheoriginatingtransaction,endpoint,evidencesource,sessioncontext,observationtime,and
correlationgroup.Evidenceitemsderivedfromthesametransactionorresponsearelinkedthroughtheirprovenance
andarenotautomaticallytreatedasindependentconfirmation.
3.4. Threatmodelandassumptions
Adversarycapabilities. Theadversarypossessesavalidauthenticatedsessionfortheprotectedapplicationandcan
issuesyntacticallyvalidHTTPrequeststhroughthesameinterfacesavailabletolegitimateusers.Theadversarycan
modify object identifiers in URI paths, query parameters, form fields, and structured request bodies. The adversary
canalsovaryrequestorderingandtiming,uselow-rateaccesspatterns,andinvokedifferentoperationsonthesameor
relatedobjects.
Theadversarymayexploitanapplicationendpointthatreturnsasuccessfulresponsedespiteanincorrectobject-
levelauthorizationdecision.Theadversarymayalsoattempttoinfluencethelearnedauthorizationstatebyrepeatedly
accessing unauthorized objects, causing objects to appear in apparently successful transactions, or using public and
aggregatedcollectionsasmisleadingauthorizationevidence.
Trusted components. The traffic observation component, its state store, and its audit records are assumed to be
protectedfromdirectmodificationbytheadversary.Themappingbetweenanauthenticatedsessionandtheobserved
subjectidentifierisassumedtobeavailablefromtheprotectedapplicationoritsaccessgateway.Thesuppliedsubject
bindingistreatedastrustedinputandisnotlearnedorreinterpretedbytheproposedmethod.Requestandresponse
contentsobservedafterTLSterminationareassumednottobealteredbetweentheobservationpointandthelearning
component.
Applicationassumptions. Theprotectedapplicationexposesoneormorebusinessobjectsthroughidentifiersvisible
inapplication-layertransactions.Thesameobjectmaybereferencedthroughdifferentendpointsorparameternames,
andtheapplicationmayreturnpublic,shared,aggregated,orsubject-specificcollections.Noassumptionismadethat
theapplicationprovidescompleteownershipmetadataoranexplicitobject-levelauthorizationpolicy.
Siqi Lin et al.: Preprintsubmittedtoarxiv Page 6 of 57

|     |     | Cross-Evidence | Authorization | State Learning |     |     |
| --- | --- | -------------- | ------------- | -------------- | --- | --- |
Scope. Theobjectiveistoidentifyobject-levelauthorizationinconsistenciesundervalidauthenticatedsessions.The
method does not evaluate the correctness of the authentication mechanism itself and does not claim to reconstruct
thecompleteinternalaccess-controlpolicy.Denial-of-serviceattacks,transport-layerattacks,clientcompromise,and
directtamperingwiththetrustedobservationinfrastructureareoutsidethescopeofthemodel.
3.5. Problemdefinition
Let
|    | { ∣𝑡𝑝 ≤𝑡 } |     |     |     |     | (6) |
| --- | ---------- | --- | --- | --- | --- | --- |
| ≤𝑡  | = 𝑇 ,      |     |     |     |     |     |
𝑖 𝑖
denotethetransactionstreamobserveduptotime𝑡.Theobjectiveistomaintainanauthorization-statestore
𝑡
from withoutaccesstotheprotectedapplication’ssourcecode,ownershipdatabase,orauthoritativeauthorization
≤𝑡
policy.
Theonlineprocesscontainstwotemporallyseparatedfunctions.Beforetheresponsetorequest𝑄 isavailable,the
𝑖
decisionfunctioncomputes
|      | (             | )   |     |     |     |     |
| ---- | ------------- | --- | --- | --- | --- | --- |
|      | , ,         |     |     |     |     | (7) |
| 𝑑 =𝑓 | 𝑄 (𝑡𝑞)− (𝑡𝑞)− | ,   |     |     |     |     |
| 𝑖    | 𝑖 𝑖           | 𝑖   |     |     |     |     |
where 𝑑 is the object-level authorization-risk decision,  is the authorization-state mapping available
|     | 𝑖   |     |     | (𝑡𝑞)− |     |     |
| --- | --- | --- | --- | ----- | --- | --- |
isthehistoricalreque𝑖standtransactioncontextavailableatthatinstant.
| immediatelybefore𝑄 | isevaluated,and |       |     |     |     |     |
| ------------------ | ---------------- | ----- | --- | --- | --- | --- |
|                    | 𝑖                | (𝑡𝑞)− |     |     |     |     |
Afterthecorrespondingresponseisobs𝑖ervedandtransaction𝑇
isformed,thestate-updatefunctioncomputes
𝑖
|      | (                      | )   |     |     |     |     |
| ---- | ---------------------- | --- | --- | --- | --- | --- |
|  𝑡𝑝 | =𝑔 𝑇 , (𝑡𝑝)− , (𝑡𝑝)− | ,   |     |     |     | (8) |
𝑖
| 𝑖   | 𝑖   | 𝑖   |     |     |     |     |
| --- | --- | --- | --- | --- | --- | --- |
Here,(𝑡𝑞 )−denotestheinstantimmediatelybeforerequest𝑄 isevaluated,and(𝑡𝑝 )−denotestheinstantimmediately
|     | 𝑖   |     |     | 𝑖   | 𝑖   |     |
| --- | --- | --- | --- | --- | --- | --- |
beforethecorrespondingtransactionupdatestheauthorizationstate.
Theupdatefunctionmustnotassumethatasuccessfulresponseisauthoritativeevidenceofauthorization.Instead,
it must determine whether the transaction contributes positive, negative, ambiguous, or inadmissible evidence and
whetherthatevidenceissufficientlyindependentfrompreviouslyobserveditems.
The problem is therefore not equivalent to binary request classification. It requires the joint maintenance of a
dynamicauthorizationstateandtheuseofthatstateinsubsequentonlinedecisions.Asuitablesolutionshouldsatisfy
thefollowingdesignrequirements.
1. Non-intrusive operation. The method should operate without application source-code modification or direct
accesstotheinternalauthorizationdatabase.
2. Action-sensitiverepresentation.Authorizationevidenceforoneoperationshouldnotautomaticallyauthorize
otheroperationsonthesameobject.
3. Uncertainty preservation. Limited or ambiguous evidence should remain provisional rather than being
convertedimmediatelyintoaconfirmedrelation.
4. Evidence-independencecontrol.Correlatedobservationsoriginatingfromthesametransaction,response,or
tightlycoupledcontextshouldnotbecountedasindependentconfirmation.
5. Contaminationresistance.Transactionsthattriggercontaminationindicatorsshouldnotpromoteauthorization
states without sufficient independent corroboration, and provisional updates should remain traceable and
correctable.
6. Authorizationlifecyclesupport.Thestatemodelshouldsupportconfidencedecay,contradiction,revocation,
expiration,andchangesinobjectownershiporaccessconditions.
7. Onlineefficiency.Statelookupandupdateoperationsshouldbesufficientlyefficientforruntimedeploymentat
aproxyorgateway.
Section4presentstheevidencemodelandauthorizationstate-transitionmechanismusedtosatisfytheserequire-
ments.
| Siqi Lin et | al.: Preprintsubmittedtoarxiv |     |     |     |     | Page 7 of 57 |
| ----------- | ----------------------------- | --- | --- | --- | --- | ------------ |

|     |     |     |     | Cross-Evidence |     | Authorization | State | Learning |     |     |
| --- | --- | --- | --- | -------------- | --- | ------------- | ----- | -------- | --- | --- |
4. Cross-evidenceauthorizationstatemodel
4.1. Authorizationevidencerepresentation
Foratenant,subject,resource,object,andaction,thecorrespondingauthorization-relationkeyisdefinedas
|     | 𝐾 =⟨ | 𝜂,𝑢,𝑟,𝑜,𝑎 | .   |     |     |     |     |     |     | (9) |
| --- | ---- | --------- | --- | --- | --- | --- | --- | --- | --- | --- |
⟩
The subject identifier 𝑢 is treated as an externally supplied and stable binding within the observation period.
Theauthorizationlearnerdoesnotmodifyorreinterpretthisbinding.Itsobjectiveislimitedtodeterminingwhether
observableruntimeevidencesupportstherelationbetweensubject𝑢,resourcetype𝑟,object𝑜,andaction𝑎.
Anauthorization-evidenceitemassociatedwithrelationkey𝐾 isrepresentedas
𝑘
|     | 𝜀    | 𝐾 ,𝑧 | ,𝑝 ,𝑞 ,𝑡 | ,𝜋 , |     |     |     |     |     | (10) |
| --- | ---- | ---- | -------- | ---- | --- | --- | --- | --- | --- | ---- |
|     | 𝑘 =⟨ | 𝑘 𝑘  | 𝑘 𝑘 𝑘    | 𝑘⟩   |     |     |     |     |     |      |
where𝑧 denotestheevidence-sourceclass,𝑝 istheevidencepolarity,𝑞 ∈[0,1]isthebasecredibility,𝑡 isthe
|                      |     | 𝑘   |                            |     | 𝑘   |     |     | 𝑘   |     | 𝑘   |
| -------------------- | --- | --- | -------------------------- | --- | --- | --- | --- | --- | --- | --- |
| observationtime,and𝜋 |     |     | istheprovenancedescriptor. |     |     |     |     |     |     |     |
𝑘
Theevidencepolarityisdefinedas
(11)
𝑝 ∈{−1,0,+1},
𝑘
where denotes positive authorization evidence, denotes negative authorization evidence, and denotes
|     |     | +1  |     |     |     | −1  |     |     | 0   |     |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
ambiguous evidence. Ambiguous evidence is retained for auditing and possible subsequent corroboration, but does
notdirectlyincreaseeitherpositiveornegativesupport.
The runtime evidence classes considered by the model are summarized in Table 3. Their interpretation depends
onlyonobservableobject-leveltransactionsemanticsanddoesnotrequireaccesstotheprotectedapplication’sinternal
authorizationpolicy.
Theevidenceinterpretationisdeliberatelyconservative.Inparticular,asuccessfulobject-specificresponseisnot
treated as self-validating authorization evidence because the protected endpoint may itself contain an authorization
defect.Similarly,theappearanceofanobjectinaresponsesupportsauthorizationonlywhentheobservableresponse
semanticsindicatethatthecollectionisscopedtothecorrespondingsubjectandcompatiblewiththetargetaction.
4.2. Evidencecredibilityandadmissibility
The credibility of an evidence item depends on the reliability of the transaction correlation, object extraction,
evidencesource,andactionmapping.Itsbasecredibilityiscalculatedas
|     |      | 𝛼 𝛼   | 𝛼 𝛼   |     |     |     |     |     |     | (12) |
| --- | ---- | ----- | ----- | --- | --- | --- | --- | --- | --- | ---- |
|     | 𝑞 =𝜅 | 𝜅𝜉 𝜉𝜎 | 𝜎𝛾 𝛾, |     |     |     |     |     |     |      |
|     | 𝑘    | 𝑘 𝑘   | 𝑘 𝑘   |     |     |     |     |     |     |      |
subjectto
|     | 𝛼 +𝛼 | +𝛼  | +𝛼 =1, | 𝛼 ,𝛼 ,𝛼 | ,𝛼 ≥0, |     |     |     |     | (13) |
| --- | ---- | --- | ------ | ------- | ------ | --- | --- | --- | --- | ---- |
|     | 𝜅    | 𝜉 𝜎 | 𝛾      | 𝜅 𝜉 𝜎   | 𝛾      |     |     |     |     |      |
where 𝜅 is the request–response correlation confidence, 𝜉 is the object-extraction and resource-alignment
|     |     | 𝑘   |     |     |     |     | 𝑘   |     |     |     |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
confidence,𝜎 isthesource-specificitycoefficient,and𝛾 istheaction-compatibilitycoefficient.Allfourfactorsare
|     |     | 𝑘   |     |     |     | 𝑘   |     |     |     |     |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
normalizedto[0,1].
Thecorrelationterm𝜅 representsthereliabilityofthemappingbetweenarequestanditscorrespondingresponse.
𝑘
The extraction term represents the confidence that an extracted value identifies a business object and has been
𝜉
𝑘
mappedtothecorrectresourcetype.Thesource-specificitycoefficient𝜎 distinguishessubject-scopedevidencefrom
𝑘
public, aggregate, or otherwise ambiguous observations. The action-compatibility coefficient prevents evidence
𝛾 𝑘
associatedwithoneoperationfrombeingautomaticallytransferredtoanotheroperation.
The weighted geometric form in Eq. (12) ensures that a low-quality factor cannot be fully compensated for by
unrelatedhigh-qualityfactors.Theexponentsallowtherelativeimportanceofthefourfactorstobecalibratedwithout
changingtheevidencemodel.
| Siqi | Lin et | al.: Preprintsubmittedtoarxiv |     |     |     |     |     |     | Page | 8 of 57 |
| ---- | ------ | ----------------------------- | --- | --- | --- | --- | --- | --- | ---- | ------- |

|     |     |     |     |     | Cross-Evidence |     | Authorization | State Learning |     |     |
| --- | --- | --- | --- | --- | -------------- | --- | ------------- | -------------- | --- | --- |
Table 3
| Runtime       | evidence |     | classes used      | by the | authorization-state |     | model.                |     |     |     |
| ------------- | -------- | --- | ----------------- | ------ | ------------------- | --- | --------------------- | --- | --- | --- |
| Evidenceclass |          |     | Observablepattern |        |                     |     | Defaultinterpretation |     |     |     |
Objectcreationor Anobjectidentifierisreturned Positivecandidateevidenceforcompatibleobject–actionrelations.
| assignment |     |     | byasuccessfulobject-creation |     |     |     |     |     |     |     |
| ---------- | --- | --- | ---------------------------- | --- | --- | --- | --- | --- | --- | --- |
orobject-assignment
transaction.
Subject-scoped Anobjectoccursinacollection Positivecandidateevidence,subjecttosource-specificityandaction
| collection |     |     | whoseobservabletransaction |     |     |     | compatibility. |     |     |     |
| ---------- | --- | --- | -------------------------- | --- | --- | --- | -------------- | --- | --- | --- |
semanticsindicatethatthe
collectionisscopedtothe
currentsubject.
Directobject Anobject-specificendpoint Provisionalevidenceonly;theresponsecannotindependentlyconfirm
| operation |     |     | returnsanapparent |     |     |     | authorization. |     |     |     |
| --------- | --- | --- | ----------------- | --- | --- | --- | -------------- | --- | --- | --- |
business-successoutcome.
Object-specific Theapplicationexplicitly Negativeevidencewhenthedenialsemanticsaresufficientlyspecific.
| denial |     |     | rejectsanoperationona |     |     |     |     |     |     |     |
| ------ | --- | --- | --------------------- | --- | --- | --- | --- | --- | --- | --- |
particularobjectthrougha
protocol-levelorbusiness-level
authorizationresult.
Object-level Anobservabletransaction Strongnegativeevidencefortheaffectedobject–actionrelation.
| revocation |     |     | indicatesremoval,transfer, |     |     |     |     |     |     |     |
| ---------- | --- | --- | -------------------------- | --- | --- | --- | --- | --- | --- | --- |
expiration,orwithdrawalof
accesstoaspecificobject.
Publicoraggregate Anobjectoccursinapublic Ambiguousevidencethatcannotdirectlyconfirmsubject-specific
| exposure |     |     | searchresult,recommendation |     |     |     | authorization. |     |     |     |
| -------- | --- | --- | --------------------------- | --- | --- | --- | -------------- | --- | --- | --- |
response,cross-subject
aggregate,orunscoped
collection.
|     | Thetemporalweightofevidenceitem𝜀 |     |     |     |     | attime𝑡isdefinedas |     |     |     |     |
| --- | -------------------------------- | --- | --- | --- | --- | ------------------ | --- | --- | --- | --- |
𝑘
|     |         |     | [      |      | ]   |     |     |     |     |      |
| --- | ------- | --- | ------ | ---- | --- | --- | --- | --- | --- | ---- |
|     |         |     |        |      |     | 𝑡≥𝑡 |     |     |     | (14) |
|     | 𝜔 (𝑡)=𝐼 | 𝑞   | exp −𝜆 | (𝑡−𝑡 | ) , | ,   |     |     |     |      |
|     | 𝑘       | 𝑘   | 𝑘 𝑧    | 𝑘 𝑘  |     | 𝑘   |     |     |     |      |
where𝜆 ≥0isthedecaycoefficientassociatedwithsourceclass𝑧 ,and𝐼 ∈{0,1}istheevidence-admissibility
|            |     | 𝑧   |     |     |     |     |     | 𝑘 𝑘 |     |     |
| ---------- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| indicator. |     | 𝑘   |     |     |     |     |     |     |     |     |
Evidenceisadmittedtotheauthorization-statemodelonlywhenthetransactionandextractionresultssatisfythe
minimumqualityrequirements:
⎧
|     |     | 1,  | 𝜅 ≥𝜃 , 𝜉 | ≥𝜃 , | 𝐾 iscomplete, |     | 𝛾 >0, |     |     |      |
| --- | --- | --- | -------- | ---- | ------------- | --- | ----- | --- | --- | ---- |
|     |     | ⎪   | 𝑘 𝜅      | 𝑘 𝜉  | 𝑘             |     | 𝑘     |     |     | (15) |
𝐼 =
|     | 𝑘   | ⎨   |     |     |     |     |     |     |     |     |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
0, otherwise,
⎪
⎩
where𝜃 and𝜃 aretheminimumcorrelationandextraction-confidencethresholds.
|     |     | 𝜅   | 𝜉   |     |     |     |     |     |     |     |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
An inadmissible evidence item can remain in the audit record but cannot change the authorization-support
profile.Thisseparationpreventsincompletetransactions,unreliableobjectextraction,andsemanticallyincompatible
observationsfrominfluencingsubsequentauthorizationdecisions.
4.3. Action-specificevidenceprojection
Let𝑎̂ denotetheactiondirectlyassociatedwithevidenceitem𝜀 ,andlet𝑎denotethetargetactionofrelationkey
|     | 𝑘   |     |     |     |     |     |     | 𝑘   |     |     |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
𝐾.Theircompatibilityisdefinedby
|     | 𝛾 =Γ(𝑎̂ | ,𝑎),                               | Γ∶ | ×  | →[0,1], |     |     |     |     | (16) |
| --- | ------- | ---------------------------------- | --- | --- | ------- | --- | --- | --- | --- | ---- |
|     | 𝑘       | 𝑘                                  |     | act | act     |     |     |     |     |      |
|     | where  | isthesetofnormalizedactionclasses. |     |     |         |     |     |     |     |      |
act
| Siqi | Lin et | al.: Preprintsubmittedtoarxiv |     |     |     |     |     |     | Page | 9 of 57 |
| ---- | ------ | ----------------------------- | --- | --- | --- | --- | --- | --- | ---- | ------- |

|     |     |     | Cross-Evidence | Authorization | State Learning |     |     |     |
| --- | --- | --- | -------------- | ------------- | -------------- | --- | --- | --- |
Thedefaultcompatibilityruleis
{
1, 𝑎̂=𝑎,
| Γ(𝑎̂,𝑎)= |     |     |     |     |     |     |     | (17) |
| -------- | --- | --- | --- | --- | --- | --- | --- | ---- |
𝑎̂≠𝑎.
0,
A nonzero cross-action value may be configured only when the application semantics provide explicit and
reproducibleevidencethatanobservationassociatedwithoneactionsupportsanotheraction.Thedefaultruletherefore
preventsevidenceforareadoperationfromconfirmingupdate,delete,export,orapprovalauthorization.
The endpoint identifier is not included in relation key because different endpoints may operate on the same
𝐾
resource–object pair. Evidence observed through distinct endpoints may support the same relation only when their
objectreferencesarealignedtothesame 𝑟,𝑜 pair.Endpointinformationremainspartoftheprovenancedescriptor
|     |     |     |     | ⟨ ⟩ |     |     |     |     |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
andisusedtoevaluateevidencedependenceandalignmentreliability.
Thisdesignpermitscontrolledcross-endpointaggregationwhilepreventingunrelatedendpointsorsimilarlyshaped
identifiersfrombeingmergedsolelybecausetheycontainthesameliteralvalue.
4.4. Provenance-awareevidenceindependence
Repeated observations are not necessarily independent. Several candidate identifiers may originate from the
same response, and the same object may occur repeatedly within one collection or a tightly coupled transaction
sequence.Countingtheseobservationsseparatelywouldallowonederivationsourcetoaccumulatedisproportionate
authorizationsupport.
| Theprovenancedescriptorofevidenceitem𝜀 |     |     |     | isrepresentedas |     |     |     |     |
| -------------------------------------- | --- | --- | --- | --------------- | --- | --- | --- | --- |
𝑘
(18)
| 𝜋   | =⟨tid ,rid | ,𝑒 ,src | ,grp , |     |     |     |     |     |
| --- | ---------- | ------- | ------ | --- | --- | --- | --- | --- |
| 𝑘   | 𝑘          | 𝑘 𝑘 𝑘   | 𝑘⟩     |     |     |     |     |     |
wheretid isthetransactionidentifier,rid istheresponseorrecordidentifier,𝑒 isthenormalizedendpoint,src
|                              | 𝑘   |     |                                  | 𝑘   |     | 𝑘   |     | 𝑘   |
| ---------------------------- | --- | --- | -------------------------------- | --- | --- | --- | --- | --- |
| istheextractionsource,andgrp |     |     | istheprovenance-groupidentifier. |     |     |     |     |     |
𝑘
Let 𝑔(𝜋 ) map a provenance descriptor to its derivation root. Two evidence items are treated as provenance-
𝑘
dependentwhen
| 𝜀   | ∼𝜀 ⟺ | 𝑔(𝜋)=𝑔(𝜋 | ).  |     |     |     |     | (19) |
| --- | ---- | -------- | --- | --- | --- | --- | --- | ---- |
| 𝑖   | 𝑗    | 𝑖        | 𝑗   |     |     |     |     |      |
Atminimum,evidenceextractedfromthesametransaction,thesameresponse,orthesamecollectioninstanceis
assignedtothesameprovenancegroup.Application-specificgroupingrulesmayadditionallyassociateobservations
producedbyasinglemulti-stepoperationwhentheyoriginatefromthesamederivationroot.
Let denotethesetofprovenancegroupscontainingadmissibleevidenceforrelationkey𝐾 bytime𝑡.Foreach
𝐾,𝑡
| group𝐺∈ | ,therepresentativepositiveandnegativeweightsare |     |     |     |     |     |     |     |
| -------- | ----------------------------------------------- | --- | --- | --- | --- | --- | --- | --- |
𝐾,𝑡
𝜔+(𝑡)=
|     | max | 𝜔 (𝑡), |     |     |     |     |     | (20) |
| --- | --- | ------ | --- | --- | --- | --- | --- | ---- |
| 𝐺   |     | 𝑘      |     |     |     |     |     |      |
𝜀 𝑘∈𝐺,𝑝 𝑘=+1
| 𝜔−(𝑡)= | max | 𝜔 (𝑡). |     |     |     |     |     | (21) |
| ------ | --- | ------ | --- | --- | --- | --- | --- | ---- |
| 𝐺      |     | 𝑘      |     |     |     |     |     |      |
𝜀 𝑘∈𝐺,𝑝 𝑘=−1
If a provenance group contains no evidence of the required polarity, the corresponding representative weight is
definedaszero.
Usingonlythemaximumweightfromeachprovenancegrouppreventsrepeatedorcorrelatedobservationsfrom
being counted as multiple independent confirmations. Evidence from distinct derivation roots can still accumulate
supportwhenitoriginatesfromprovenance-independenttransactions.
| Siqi Lin et | al.: Preprintsubmittedtoarxiv |     |     |     |     |     | Page | 10 of 57 |
| ----------- | ----------------------------- | --- | --- | --- | --- | --- | ---- | -------- |

|     |     |     |     | Cross-Evidence | Authorization | State Learning |     |     |
| --- | --- | --- | --- | -------------- | ------------- | -------------- | --- | --- |
4.5. Positiveandnegativesupportaggregation
Forrelationkey𝐾,positiveandnegativesupportattime𝑡areaggregatedacrossprovenancegroupsas
|          |     | ∏ ( |         | )   |     |     |     |      |
| -------- | --- | --- | ------- | --- | --- | --- | --- | ---- |
| 𝑐+(𝐾)=1− |     |     | 1−𝜔+(𝑡) | ,   |     |     |     | (22) |
| 𝑡        |     |     | 𝐺       |     |     |     |     |      |
𝐺∈
𝐾,𝑡
|          |     | ∏ ( |         | )   |     |     |     |      |
| -------- | --- | --- | ------- | --- | --- | --- | --- | ---- |
| 𝑐−(𝐾)=1− |     |     | 1−𝜔−(𝑡) | .   |     |     |     | (23) |
| 𝑡        |     |     | 𝐺       |     |     |     |     |      |
𝐺∈
𝐾,𝑡
Theevidence-supportprofileistherefore
|       | ⟨           |     | ⟩   |     |     |     |     |      |
| ----- | ----------- | --- | --- | --- | --- | --- | --- | ---- |
| 𝐜(𝐾)= | 𝑐+(𝐾),𝑐−(𝐾) |     | .   |     |     |     |     | (24) |
| 𝑡     |             | 𝑡 𝑡 |     |     |     |     |     |      |
The multiplicative-complement aggregation has three relevant properties. First, each additional provenance-
independentgroupcanincreasesupportwithoutcausingtheresulttoexceedone.Second,repeatedevidencefromthe
samederivationrootcannotaccumulatewithoutboundbecauseonlythemaximumgroup-levelweightisused.Third,
positiveandnegativesupportremainseparateratherthanbeingcollapsedintoascalarwhoseopposingcomponents
maycancel.
Thenumbersofindependentlycorroboratingpositiveandnegativegroupsaredefinedas
∑
| 𝑛+(𝐾)= |     | [ 𝜔+(𝑡)≥𝜃 |     | ]   |     |     |     | (25) |
| ------ | --- | --------- | --- | --- | --- | --- | --- | ---- |
|        |     | 𝕀         | 𝑔   | ,   |     |     |     |      |
| 𝑡      |     | 𝐺         |     |     |     |     |     |      |
𝐺∈
𝐾,𝑡
|        | ∑   | [         |     | ]   |     |     |     |      |
| ------ | --- | --------- | --- | --- | --- | --- | --- | ---- |
| 𝑛−(𝐾)= |     | 𝕀 𝜔−(𝑡)≥𝜃 |     | ,   |     |     |     | (26) |
| 𝑡      |     | 𝐺         | 𝑔   |     |     |     |     |      |
𝐺∈
𝐾,𝑡
where𝜃 istheminimumgroup-levelcorroborationthresholdand𝕀[⋅]istheindicatorfunction.
𝑔
The independent-group counts are maintained in addition to the aggregated support. Consequently, one high-
credibility transaction can establish strong candidate evidence but cannot independently satisfy a confirmation rule
thatrequiresmultipleprovenance-independentgroups.
4.6. Authorization-stateinterpretation
The lifecycle state of relation key 𝐾 is interpreted using its positive support, negative support, number of
independentprovenancegroups,andexplicitlifecycleevidence.
AnUnknownrelationhasinsufficientadmissibleevidence.ACandidaterelationhasprovisionalpositivesupport
buthasnotsatisfiedtheconfidenceandindependencerequirementsforconfirmation.AConfirmedrelationissupported
bysufficientlycrediblepositiveevidencefrommultipleindependentprovenancegroups.
A Conflicted relation contains materially inconsistent evidence. This state applies when positive authorization
observations are contradicted by reliable negative evidence, or when the provenance of previously accumulated
evidenceindicatespossiblecontamination.TheConflicted statecharacterizestheevidenceassociatedwithaspecific
subject–resource–object–actionrelationanddoesnotcharacterizethesubjectortransactionsourceitself.
A relation has been invalidated by an explicit trusted object-level revocation signal or by sufficiently
Revoked
strongindependentnegativeevidenceaftertherelationwasestablished.AnExpiredrelationhaslosttemporalvalidity
becauseitssupportingevidencehasdecayedorexceededtheconfiguredlifetime.
Theminimumconfirmationconditionis
| 𝑐+(𝐾)≥𝜃 |      |     | 𝑛+(𝐾)≥𝑚 |      | 𝑐−(𝐾)<𝜃 | ,   |     | (27) |
| ------- | ---- | --- | ------- | ---- | ------- | --- | --- | ---- |
|         | conf | ∧   |         | conf | ∧       | neg |     |      |
| 𝑡       |      |     | 𝑡       |      | 𝑡       |     |     |      |
where𝜃 isthepositive-supportthreshold,𝑚 ≥2istheminimumnumberofindependentprovenancegroups,
|     | conf |     |     |     | conf |     |     |     |
| --- | ---- | --- | --- | --- | ---- | --- | --- | --- |
and𝜃 isthemaximumnegativesupportpermittedforconfirmation.
neg
Arelationsatisfiestheconflictconditionwhen
| Siqi Lin et | al.: Preprintsubmittedtoarxiv |     |     |     |     |     | Page | 11 of 57 |
| ----------- | ----------------------------- | --- | --- | --- | --- | --- | ---- | -------- |

|         |           | Cross-Evidence | Authorization | State Learning |     |      |
| ------- | --------- | -------------- | ------------- | -------------- | --- | ---- |
| 𝑐+(𝐾)≥𝜃 | ∧ 𝑐−(𝐾)≥𝜃 | ,              |               |                |     | (28) |
| 𝑡       | pos 𝑡     | conflict       |               |                |     |      |
where𝜃 and𝜃 aretheminimumpositiveandnegativesupportthresholdsforidentifyingmaterialevidence
pos conflict
inconsistency.
Arelationsatisfiestheevidence-basedrevocationconditionwhen
| 𝑐−(𝐾)≥𝜃 | ∧ 𝑛−(𝐾)≥𝑚 | ,   |     |     |     | (29) |
| ------- | --------- | --- | --- | --- | --- | ---- |
| 𝑡       | rev 𝑡     | rev |     |     |     |      |
where𝜃 istherevocation-supportthresholdand𝑚 istherequirednumberofindependentnegativeprovenance
|     | rev |     | rev |     |     |     |
| --- | --- | --- | --- | --- | --- | --- |
groups. An explicitly trusted object-level revocation signal may trigger revocation without waiting for repeated
observations.
Equations(27)–(29)definetheevidenceconditionsassociatedwiththelifecyclestates.Theydonotdeterminethe
completetransitionprecedence.Theorderingofconflictingconditions,rollbackbehavior,expiration,andconcurrent
stateupdatesisdefinedbytheonlineprocedureinSection5.
4.7. Modelproperties
Thecross-evidenceauthorization-statemodelmaintainsfiveprincipalproperties.
Noself-confirmation. EvidencederivedfromasingleprovenancegroupcannotindependentlyestablishaConfirmed
| relationbecause𝑚 | ≥2. |     |     |     |     |     |
| ---------------- | --- | --- | --- | --- | --- | --- |
conf
Actionisolation. Evidenceforaction𝑎̂cannotsupportadifferentaction𝑎unlessanexplicitnonzerocompatibility
valueΓ(𝑎̂,𝑎)hasbeendefined.
Boundedprovenancecontribution. Repeatedevidencederivedfromthesamerootcontributesatmostthelargest
positiveandnegativeweightsassignedtoitsprovenancegroup.
Positive and negative evidence are maintained independently. Strong contradictory evidence is
Conflict visibility.
thereforerepresentedbyaConflictedstateratherthanbeingconcealedthroughscalarcancellation.
Temporal boundedness. Evidence is subject to source-specific temporal decay. Historical observations therefore
cannotprovidepermanentauthorizationsupportunlesstheyarerefreshedbyadmissibleevidence.
These properties provide the evidence and state foundation for the online update and authorization-decision
procedurespresentedinSection5.
5. Onlinestateupdateandauthorizationdecision
5.1. Onlineprocessingsequence
Theonlineprocedureseparatesrequest-timeauthorization-riskassessmentfromresponse-timestatelearning.This
separationensuresthattheresponsegeneratedforarequestcannotretrospectivelyvalidatethesamerequest.
Foreachcandidateobjectreference 𝑟 ,𝑜 𝑖𝑗⟩∈ extractedfromrequest𝑄 ,thecomponentconstructsarelation
|     |     | ⟨ 𝑖𝑗 | 𝑖   |     | 𝑖   |     |
| --- | --- | ---- | --- | --- | --- | --- |
key
|                                            | ⟨ ⟩           |     |     |     |     |      |
| ------------------------------------------ | ------------- | --- | --- | --- | --- | ---- |
| 𝐾                                          | = 𝜂,𝑢,𝑟 ,𝑜 ,𝑎 | .   |     |     |     | (30) |
| 𝑖𝑗                                         | 𝑖 𝑖 𝑖𝑗 𝑖𝑗 𝑖   |     |     |     |     |      |
| Thesetofrelationkeysassociatedwithrequest𝑄 |               |     | is  |     |     |      |
𝑖
|     | { ⟨ ⟩ ∈} |     |     |     |     |      |
| --- | --------- | --- | --- | --- | --- | ---- |
|  = | 𝐾 ∣ 𝑟 ,𝑜  | .   |     |     |     | (31) |
| 𝑖   | 𝑖𝑗 𝑖𝑗 𝑖𝑗  | 𝑖   |     |     |     |      |
At request-arrival time 𝑡𝑞, the component retrieves the authorization states associated with  and produces an
𝑖
𝑖
object-level authorization-risk decision. The decision uses only evidence observed before (𝑡𝑞 )−. If the request is
𝑖
| Siqi Lin et | al.: Preprintsubmittedtoarxiv |     |     |     |     | Page 12 of 57 |
| ----------- | ----------------------------- | --- | --- | --- | --- | ------------- |

|     |     |     |     |     | Cross-Evidence |     | Authorization | State Learning |     |     |     |
| --- | --- | --- | --- | --- | -------------- | --- | ------------- | -------------- | --- | --- | --- |
forwarded, the corresponding response 𝑃 is subsequently correlated with 𝑄, producing complete transaction 𝑇 at
|     |     |     |     |     |     | 𝑖   |     |     | 𝑖   |     | 𝑖   |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
time𝑡𝑝.
𝑖
The response-time procedure extracts authorization-relevant evidence from 𝑇, evaluates its admissibility and
𝑖
provenance, and atomically updates the affected authorization relations. The updated state becomes available only
torequestsevaluatedaftertheupdatehasbeencommitted.
Thecompleteprocessingsequenceistherefore
|     | ⟶  |     |       |     | ⟶Δ |     | ⟶  |     |     |     | (32) |
| --- | --- | --- | ----- | --- | --- | --- | --- | --- | --- | --- | ---- |
|     | 𝑄   |     | ⟶𝑑 ⟶𝑃 |     | ⟶𝑇  |     |     | 𝑡𝑝, |     |     |      |
|     | 𝑖   | 𝑖   | 𝑖     | 𝑖   | 𝑖   |     | 𝑖   |     |     |     |      |
𝑖
where𝑑 istherequest-timedecisionandΔ isthesetofevidenceitemsextractedfromtransaction𝑇.
|     |     | 𝑖   |     |     |     |     | 𝑖   |     |     | 𝑖   |     |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
5.2. Request-timestateretrieval
Beforeevaluatingrequest𝑄,theruntimecomponentretrievesthemostrecentcommittedstateforeach𝐾 ∈ .
|     |     |     |     | 𝑖   |     |     |     |     |     |     | 𝑖   |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
Let
|     |       |      | ⟨           |      |         |          | ⟩       |     |     |     |      |
| --- | ----- | ---- | ----------- | ---- | ------- | -------- | ------- | --- | --- | --- | ---- |
|     |      | (𝐾)= | 𝑠p re (𝐾),𝐜 | p re | (𝐾),Π p | re (𝐾),𝜏 | pre (𝐾) | .   |     |     | (33) |
|     | (𝑡𝑞)− |      | 𝑖           | 𝑖    | 𝑖       |          | 𝑖       |     |     |     |      |
𝑖
denotethestateavailableimmediatelybeforerequestevaluation,where
|     | 𝐜−(𝐾)= | ⟨   | 𝑐+(𝐾),𝑐−(𝐾) | ⟩   | .   |     |     |     |     |     | (34) |
| --- | ------ | --- | ----------- | --- | --- | --- | --- | --- | --- | --- | ---- |
|     | 𝑖      |     | 𝑖 𝑖         |     |     |     |     |     |     |     |      |
Here, the superscript attached to the state variables denotes the instant before the current request is evaluated
−
andshouldnotbeconfusedwithnegativeevidencesupport.
Temporal decay is evaluated lazily when a relation is retrieved. For each provenance group 𝐺 associated with
relationkey𝐾,itsrepresentativeweightisupdatedtotherequest-arrivaltimeas
|     | 𝜔𝑝 (𝑡𝑞 | )=𝜔𝑝 |           | [    | ( 𝑡𝑞 | )]  |          |     |     |     | (35) |
| --- | ------ | ---- | --------- | ---- | ---- | --- | -------- | --- | --- | --- | ---- |
|     |        |      | (𝑡 𝐺 )exp | −𝜆 𝐺 | −𝑡   | 𝐺 , | 𝑝∈{+,−}, |     |     |     |      |
|     | 𝐺      | 𝑖    | 𝐺         |      | 𝑖    |     |          |     |     |     |      |
where𝑡 isthemostrecentevaluationtimeofprovenancegroup𝐺,and𝜆 isthedecaycoefficientinheritedfrom
|     |     | 𝐺   |     |     |     |     |     |     | 𝐺   |     |     |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
itsevidence-sourceclass.
The positive and negative support values are then evaluated using Eqs. (22) and (23). Lazy evaluation avoids
periodicscansofthecompleteauthorization-statestorewhilepreservingtime-dependentevidencevalidity.
Ifnostateexistsforrelationkey𝐾,thecomponentinitializes
|     |         |      | ⟨        |       | ,∅,𝑡𝑞 | ⟩   |     |     |     |     |      |
| --- | ------- | ---- | -------- | ----- | ----- | --- | --- | --- | --- | --- | ---- |
|     |  (𝑡𝑞)− | (𝐾)= | Unknown, | ⟨0,0⟩ |       | .   |     |     |     |     | (36) |
𝑖
𝑖
TheinitializationofanUnknownrelationdoesnotimplythattherequestedoperationisunauthorized.Itindicates
onlythattheruntimecomponentlackssufficientadmissibleevidenceforthecorrespondingrelation.
5.3. Object-levelauthorization-riskevaluation
Thestateofarelationisconvertedintoanobject-levelriskvaluethroughastate-dependentprioranditspositive
andnegativeevidencesupport.Forrelationkey𝐾,theriskvalueatrequest-arrivaltimeisdefinedas
|     |           |     | [ (   | 𝑠pre | )   |         |       | ]   |     |     |      |
| --- | --------- | --- | ----- | ---- | --- | ------- | ----- | --- | --- | --- | ---- |
|     | 𝜌(𝐾)=clip |     | 𝛽     | (𝐾)  | +𝜇  | 𝑐−(𝐾)−𝜇 | 𝑐+(𝐾) | .   |     |     | (37) |
|     | 𝑖         |     | [0,1] | 𝑖    | −   | 𝑖       | + 𝑖   |     |     |     |      |
where𝛽(𝑠)isthepriorriskassociatedwithlifecyclestate𝑠,𝜇 ≥0controlsthecontributionofnegativeevidence,
−
≥0controlstheriskreductioncontributedbypositiveevidence,and
𝜇 +
|     | clip | (𝑥)=min{1,max{0,𝑥}}. |     |     |     |     |     |     |     |     | (38) |
| --- | ---- | -------------------- | --- | --- | --- | --- | --- | --- | --- | --- | ---- |
[0,1]
| Siqi | Lin et | al.: Preprintsubmittedtoarxiv |     |     |     |     |     |     |     | Page | 13 of 57 |
| ---- | ------ | ----------------------------- | --- | --- | --- | --- | --- | --- | --- | ---- | -------- |

|     |     |     | Cross-Evidence | Authorization | State Learning |     |     |
| --- | --- | --- | -------------- | ------------- | -------------- | --- | --- |
Thestatepriorssatisfytheordering
𝛽(Confirmed)<𝛽(Candidate)<𝛽(Unknown)≤𝛽(Expired)<𝛽(Conflicted)<𝛽(Revoked). (39)
This ordering reflects the evidential meaning of each lifecycle state. A Confirmed relation has the lowest prior
risk, whereas a relation has the highest. A relation is assigned a high risk because its positive
|     | Revoked |     |     | Conflicted |     |     |     |
| --- | ------- | --- | --- | ---------- | --- | --- | --- |
andnegativeevidencearemateriallyinconsistent.AnUnknownrelationisassignedanintermediatepriorbecausethe
absenceofevidenceisnotequivalenttoevidenceofunauthorizedaccess.
Forarequestcontainingmultipleobjectreferences,therequest-levelriskisconservativelyaggregatedas
(40)
| 𝜌 = | max𝜌(𝐾). |     |     |     |     |     |     |
| --- | -------- | --- | --- | --- | --- | --- | --- |
| 𝑖   | 𝐾∈ 𝑖    |     |     |     |     |     |     |
𝑖
The maximum operator prevents a low-risk relation from concealing another object reference with a high-risk
authorization state. This rule is particularly relevant to batch requests and structured payloads that contain several
objectidentifiers.
Therequest-timedecisionis
|     | Allow, | 𝜌 <𝜃     | ,   |     |     |     |     |
| --- | ------ | -------- | --- | --- | --- | --- | --- |
|     | ⎧      | 𝑖 review |     |     |     |     |     |
⎪
| 𝑑 = | Review,  | 𝜃 ≤𝜌   | <𝜃 ,    |     |     |     | (41) |
| --- | -------- | ------ | ------- | --- | --- | --- | ---- |
| 𝑖   | ⎨        | review | 𝑖 block |     |     |     |      |
|     | ⎪        | ≥𝜃     |         |     |     |     |      |
|     | ⎩ Block, | 𝜌      | ,       |     |     |     |      |
𝑖 block
where
| 0≤𝜃 | <𝜃  | ≤1. |     |     |     |     | (42) |
| --- | --- | --- | --- | --- | --- | --- | ---- |
review block
In passive deployment, the labels in Eq. (41) represent risk categories for logging and retrospective analysis. In
inline deployment, they can be mapped to forwarding, secondary verification, rate limitation, or blocking actions
accordingtotheconfiguredenforcementpolicy.
The authorization-state model supplies object-level evidence to the decision function but does not replace the
protectedapplication’sownauthorizationmechanism.Alowruntimeriskthereforeindicatesthattheobservedrelation
issufficientlysupportedbyexternalevidence;itdoesnotconstituteanauthoritativeaccess-controldecision.
5.4. Cold-startdecisionpolicy
Duringcoldstart,alargeproportionofrelationkeysmaybeintheUnknownstate.Treatingeveryunknownrelation
as a confirmed violation would produce excessive false positives, whereas allowing all unknown relations without
observationwouldprovidelittleprotection.
Theruntimecomponentthereforesupportsthreedeploymentpolicies.
The cold-start policy changes only the enforcement treatment of an relation. It does not change the
Unknown
evidencerequiredforpromotiontoCandidateorConfirmed.Consequently,relaxingenforcementduringinitiallearning
doesnotallowasinglesuccessfulrequesttoconfirmitsownauthorizationrelation.
Actionswithsubstantialstate-changingeffectsmaybeassignedhigherdecisionpriorsthanread-onlyactions.Such
configurationisappliedtotheobjectaction𝑎anddoesnotrequireinferenceofsubjectroles,organizationalprivilege
levels,oridentityattributes.
5.5. Response-timeevidencegeneration
Afterresponse𝑃 isobserved,transaction𝑇 isprocessedbyanevidence-extractionfunction
|             |                               | 𝑖   |     | 𝑖   |     |      |          |
| ----------- | ----------------------------- | --- | --- | --- | --- | ---- | -------- |
| Δ          |                               |     |     |     |     |      | (43)     |
| 𝑖           | =Φ(𝑇), 𝑖                      |     |     |     |     |      |          |
| Siqi Lin et | al.: Preprintsubmittedtoarxiv |     |     |     |     | Page | 14 of 57 |

|     |     |     | Cross-Evidence | Authorization | State Learning |     |     |
| --- | --- | --- | -------------- | ------------- | -------------- | --- | --- |
Table 4
| Decision policies | for relations      | without | established | authorization | evidence. |     |     |
| ----------------- | ------------------ | ------- | ----------- | ------------- | --------- | --- | --- |
| Policy            | Treatmentofunknown |         |             | Intendeduse   |           |     |     |
relations
Observation Therequestisforwarded Initialdeployment,modelcalibration,andretrospectivevalidation.
andtheresulting
transactionisusedfor
evidencecollection.
Review Therequestisforwarded Gradualactivationinenvironmentswhereblockingunknownrelationsisnot
|     | orchallengedaccordingto |     |     | acceptable. |     |     |     |
| --- | ----------------------- | --- | --- | ----------- | --- | --- | --- |
thesurroundinggateway
policyandisassignedan
elevatedauditpriority.
Enforcement Unknownrelations Maturedeploymentswithsufficientauthorization-statecoverage.
associatedwithdesignated
sensitiveactionsmaybe
blockedorrequire
additionalverification.
whereeach
| 𝜀 ∈Δ |     |     |     |     |     |     | (44) |
| ----- | --- | --- | --- | --- | --- | --- | ---- |
| 𝑘     | 𝑖   |     |     |     |     |     |      |
isrepresentedaccordingtoEq.(10).
Evidenceextractionincludesfouroperations:
| 1. correlatingtherequestandresponseandevaluating𝜅 |     |     |     |     | ;   |     |     |
| ------------------------------------------------- | --- | --- | --- | --- | --- | --- | --- |
𝑘
2. extractingcandidateobjectreferencesandmappingthemtoresource–objectpairs;
3. normalizingtherequestedactionandevaluatingactioncompatibility;
4. assigningevidencepolarity,sourceclass,credibilityfactors,andprovenanceinformation.
Theextractedsetisdividedintoadmitted,held,andrejectedevidence:
| Δ  | =Δadm∪Δhold∪Δrej, |     |     |     |     |     | (45) |
| --- | -------------------- | --- | --- | --- | --- | --- | ---- |
| 𝑖   | 𝑖                    | 𝑖   | 𝑖   |     |     |     |      |
withthethreesubsetsbeingmutuallydisjoint.
RejectedevidencefailsthebasicadmissibilityrequirementsinEq.(15)andcannotmodifyauthorizationsupport.
Heldevidencesatisfiesthebasicqualityrequirementsbutistemporarilypreventedfrompromotinganauthorization
relationbecausethetransactiontriggersoneormorecontaminationindicators.Admittedevidenceiseligibletoupdate
thestatemodel.
Let𝑏 ∈{0,1}denotethepromotion-gateresultforevidenceitem𝜀 .Itsonlineadmissionruleis
𝑘 𝑘
|          |     |       | (    |        | )   |     |      |
| -------- | --- | ----- | ---- | ------ | --- | --- | ---- |
| 𝜀 ∈Δadm | ⟺   | 𝐼 =1∧ | 𝑝 ≤0 | ∨ 𝑏 =1 | .   |     | (46) |
| 𝑘        | 𝑖   | 𝑘     | 𝑘    | 𝑘      |     |     |      |
Positiveevidencewith𝐼 =1and𝑏 =0isplacedinΔhold.Itremainsavailableforauditandlatercorroboration
|     |     | 𝑘   | 𝑘   |     | 𝑖   |     |     |
| --- | --- | --- | --- | --- | --- | --- | --- |
butdoesnotincreasepositiveauthorizationsupport.Negativeevidenceisnotautomaticallydiscardedbythepositive-
evidencepromotiongatebecausedoingsocouldconcealobject-specificdenialsorrevocationinformation.
Theconstructionofcontaminationindicatorsandthesubsequentreleaseorrollbackofheldevidencearepresented
inSection6.Theonlineprocedureinthissectiontreats𝑏 asadeterministicgatesuppliedbythatmechanism.
𝑘
| Siqi Lin et | al.: Preprintsubmittedtoarxiv |     |     |     |     | Page | 15 of 57 |
| ----------- | ----------------------------- | --- | --- | --- | --- | ---- | -------- |

|     |     | Cross-Evidence | Authorization | State Learning |     |
| --- | --- | -------------- | ------------- | -------------- | --- |
5.6. Provenance-groupupdate
Foreachadmittedevidenceitem𝜀 ,theruntimecomponentidentifiesitsrelationkey𝐾 andprovenancegroup
𝑘 𝑘
𝐺 =𝑔(𝜋 ).Ifthegroupdoesnotexist,anewgrouprecordiscreated.Otherwise,theexistingrepresentativeweights
𝑘 𝑘
arefirstdecayedtoresponse-observationtime𝑡𝑝.
𝑖
| Forpolarity𝑝 | =+1,thepositiverepresentativeweightbecomes |     |     |     |     |
| ------------ | ------------------------------------------ | --- | --- | --- | --- |
𝑘
|     | {               | }     |     |     |      |
| --- | --------------- | ----- | --- | --- | ---- |
| 𝜔+  | (𝑡𝑝 𝜔̂+ (𝑡𝑝 ),𝜔 | (𝑡𝑝 , |     |     | (47) |
|     | )=max           | 𝑘 )   |     |     |      |
| 𝐺 𝑘 | 𝑖 𝐺 𝑘 𝑖         | 𝑖     |     |     |      |
where
[ ( ) ]
| 𝜔̂+                                                       | (𝑡𝑝 )=𝜔+ (𝑡 )exp −𝜆 | 𝑡𝑝 −𝑡 |     |     | (48) |
| --------------------------------------------------------- | ------------------- | ----- | --- | --- | ---- |
| 𝐺                                                         | 𝑖 𝐺 𝐺               | 𝐺 𝑖 𝐺 |     |     |      |
| 𝑘                                                         | 𝑘                   | 𝑘     |     |     |      |
| isthepreviousgroupweightdecayedfromitslastevaluationtime𝑡 |                     |       |     | .   |      |
𝐺
| Similarly,forpolarity𝑝 | =−1, |     |     |     |     |
| ---------------------- | ---- | --- | --- | --- | --- |
𝑘
|     | {                     | }       |     |     |      |
| --- | --------------------- | ------- | --- | --- | ---- |
| 𝜔−  | (𝑡𝑝 )=max 𝜔̂− (𝑡𝑝 ),𝜔 | (𝑡𝑝 ) . |     |     | (49) |
| 𝐺   | 𝑖 𝐺 𝑖                 | 𝑘 𝑖     |     |     |      |
| 𝑘   | 𝑘                     |         |     |     |      |
Evidencewith𝑝 =0isretainedinprovenancebutdoesnotdirectlymodifyeitherrepresentativesupportvalue.
𝑘
After all admitted evidence items associated with relation key have been processed, the runtime component
𝐾
recalculates
|        | ⟨               | ⟩   |     |     |      |
| ------ | --------------- | --- | --- | --- | ---- |
| 𝐜 (𝐾)= | 𝑐 + (𝐾),𝑐 − (𝐾) |     |     |     | (50) |
| 𝑡𝑝     | 𝑝 𝑝             |     |     |     |      |
| 𝑖      | 𝑡 𝑡             |     |     |     |      |
|        | 𝑖 𝑖             |     |     |     |      |
andthecorrespondingindependent-groupcounts𝑛+(𝐾)and𝑛−(𝐾).
|     |     |     | 𝑡𝑝  | 𝑡𝑝  |     |
| --- | --- | --- | --- | --- | --- |
|     |     |     | 𝑖   | 𝑖   |     |
5.7. Lifecycletransitionprecedence
Severallifecycleconditionsmaybecometrueatthesameupdatetime.Forexample,arelationmayretainsubstantial
positive support while also receiving reliable negative evidence. The state-transition procedure therefore applies
explicitprecedenceratherthanevaluatingconditionsindependently.
Let
| 𝑠−(𝐾)=𝑠 | (𝑡𝑝)− (𝐾) |     |     |     | (51) |
| ------- | --------- | --- | --- | --- | ---- |
𝑖
| denotethestatebeforetransaction𝑇 |     | iscommitted,andlet |     |     |     |
| -------------------------------- | --- | ------------------ | --- | --- | --- |
𝑖
| 𝑠+(𝐾)=𝑠 | 𝑡𝑝(𝐾) |     |     |     | (52) |
| ------- | ----- | --- | --- | --- | ---- |
𝑖
denotetheresultingstate.ThetransitionprecedenceisshowninTable5.
Let denote the maximum configured lifetime of positive support for relation key 𝐾. The expiration
| Δ   | life (𝐾) |     |     |     |     |
| --- | -------- | --- | --- | --- | --- |
conditionis
| 𝑡𝑝 −𝜏+(𝐾)≥Δ |      | 𝑐+(𝐾)<𝜃 |     |     | (53) |
| ----------- | ---- | ------- | --- | --- | ---- |
|             | (𝐾)  | ∨       | ,   |     |      |
| 𝑖           | life | 𝑡𝑝 exp  |     |     |      |
𝑖
where𝜏+(𝐾)isthemostrecenttimeatwhichadmissiblepositiveevidencerefreshedrelation𝐾,and𝜃 isthe
exp
minimumpositivesupportrequiredtoretaintemporalvalidity.
Theresultingstatecanbeexpressedas
| Siqi Lin et | al.: Preprintsubmittedtoarxiv |     |     |     | Page 16 of 57 |
| ----------- | ----------------------------- | --- | --- | --- | ------------- |

|     |     |     |     | Cross-Evidence |     | Authorization | State Learning |     |     |
| --- | --- | --- | --- | -------------- | --- | ------------- | -------------- | --- | --- |
Table 5
| Precedence | of        | online authorization-state |     |     | transitions. |           |           |     |     |
| ---------- | --------- | -------------------------- | --- | --- | ------------ | --------- | --------- | --- | --- |
| Order      | Condition |                            |     |     |              | Resulting | Rationale |     |     |
state
1 Atrustedobject-levelrevocation Revoked Explicitrevocationhaspriorityoverpreviouslyaccumulated
|     | signalisadmitted. |     |     |     |     |     | positivesupport. |     |     |
| --- | ----------------- | --- | --- | --- | --- | --- | ---------------- | --- | --- |
TheconflictconditioninEq.(28)
2 Conflicted Materialpositiveandnegativeevidencemustremainvisible
issatisfied. ratherthanbeingcollapsedintoeitherauthorizationordenial.
3 Theevidence-basedrevocation Revoked Independentnegativeevidenceinvalidatesthepreviously
|     | conditioninEq.(29)issatisfied |     |     |     |     |     | supportedrelation. |     |     |
| --- | ----------------------------- | --- | --- | --- | --- | --- | ------------------ | --- | --- |
withoutmaterialpositiveconflict.
4 Therelationhasexceededits Expired Previouslyestablishedevidenceisnolongertemporallyvalid.
lifetimeoritspositivesupporthas
fallenbelowtheexpiration
threshold.
5 Theconfirmationconditionin Confirmed Sufficientpositivesupporthasbeenobtainedfrom
Eq.(27)issatisfied.
independentprovenancegroups.
6 Positiveadmissibleevidenceexists Candidate Therelationremainsprovisional.
butconfirmationrequirementsare
notsatisfied.
7 Noadmissibleevidencesupports Unknown Thecomponenthasnosufficientevidence-basedrelation.
anotherlifecyclestate.
|     |     | (   |     |     |     |     | )   |     |     |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
(𝐾),𝑡𝑝
|     | 𝑠+(𝐾)=                              | 𝑠−(𝐾),𝐜 | 𝑡𝑝 (𝐾),𝑛+ | (𝐾),𝑛− |     | (𝐾),Π 𝑡𝑝 | ,   |     | (54) |
| --- | ------------------------------------ | ------- | --------- | ------ | --- | -------- | --- | --- | ---- |
|     |                                      |         |           | 𝑡𝑝     | 𝑡𝑝  |          | 𝑖   |     |      |
|     |                                      |         | 𝑖         | 𝑖      | 𝑖   | 𝑖        |     |     |      |
|     | where appliestheprecedenceinTable5. |         |           |        |     |          |     |     |      |
A Revoked relation is not restored by ordinary positive evidence alone. Its reactivation requires explicit and
independently verifiable object-level reauthorization evidence. Similarly, evidence that has been held because of
contamination indicators cannot promote a relation until the hold condition is resolved. These lifecycle operations
arespecifiedinSection6.
5.8. Atomicstatecommit
All evidence and state changes caused by one completed transaction are committed atomically for each affected
relationkey.Forrelation𝐾,thecommittedrecordis
|     |                                                      | ⟨         |         |         |         |       | ⟩   |     |      |
| --- | ---------------------------------------------------- | --------- | ------- | ------- | ------- | ----- | --- | --- | ---- |
|     | 𝑅 𝑡𝑝(𝐾)=                                             | 𝑠 𝑡𝑝(𝐾),𝐜 | 𝑡𝑝(𝐾),Π | 𝑡𝑝(𝐾),𝜏 | 𝑡𝑝(𝐾),𝑣 | 𝑡𝑝(𝐾) | ,   |     | (55) |
|     | 𝑖                                                    | 𝑖         | 𝑖       | 𝑖       | 𝑖       | 𝑖     |     |     |      |
|     | where𝑣 𝑡𝑝(𝐾)isamonotonicallyincreasingversionnumber. |           |         |         |         |       |     |     |      |
Theupda𝑖teprocedurereadsversion𝑣−(𝐾),computesthenewprovenance,supportprofile,andlifecyclestate,and
commitstheresultonlyifthestoredversionremainsequalto𝑣−(𝐾).Otherwise,theprocedurereloadsthecurrentstate
andrepeatstheupdate.Thiscompare-and-commitrulepreventslostupdateswhenseveralresponsesaffectthesame
relationconcurrently.
Foratransactioncontainingseveraldistinctrelationkeys,updatesmaybecommittedindependentlybecausethe
authorizationstateismaintainedperkey.Ifanapplicationoperationrequiresallreferencedobjectstobeupdatedasone
indivisiblebusinessunit,thedeploymentmaygrouptheaffectedkeysunderthesametransactioncommitidentifier.
Thegroupedcommitpreservestransaction-leveltraceabilitywithoutmergingtheirauthorizationevidence.
5.9. Out-of-orderanddelayedresponses
Concurrent requests may complete in a different order from their arrival order. The state learner therefore
|     |     |     | 𝑡𝑞  |     |     |     | 𝑡𝑝  |     |     |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
distinguishes request time from response-observation time and retains the original evidence observation time
|     |     |     | 𝑖   |     |     |     | 𝑖   |     |     |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
ineachprovenancerecord.
| Siqi | Lin et al.: | Preprintsubmittedtoarxiv |     |     |     |     |     | Page | 17 of 57 |
| ---- | ----------- | ------------------------ | --- | --- | --- | --- | --- | ---- | -------- |

Cross-Evidence Authorization State Learning
Stateupdatesarecommittedinresponse-observationorder,buttemporalweightsareevaluatedusingtheevidence
timestamp𝑡 .Consequently,adelayedresponsecannotbetreatedasnewlygeneratedevidencemerelybecauseitwas
𝑘
processedlater.
Fortwotransactions𝑇 and𝑇 affectingthesamerelation,itispossiblethat
𝑖 𝑗
𝑡𝑞 <𝑡𝑞 ∧ 𝑡𝑝 >𝑡𝑝. (56)
𝑖 𝑗 𝑖 𝑗
Inthiscase,𝑇 iscommittedfirst.When𝑇 issubsequentlyprocessed,theversionedupdateprocedurerecomputes
𝑗 𝑖
itscontributionagainstthelatestcommittedstate.Theevidencetimestampremains𝑡𝑝orthemorepreciseapplication
𝑖
eventtimewhensuchavalueisavailable.
Astaleresponseisnotpermittedtooverwriteamorerecenttrustedrevocationorreauthorizationrecord.Lifecycle
eventsthereforecarrytheirowneventtimeandprecedencemetadata.Detailedhandlingofrevocation,reauthorization,
androllbackorderingispresentedinSection6.
5.10. Onlineupdateprocedure
Foreachcompletedtransaction𝑇,theresponse-timeupdateprocedureperformsthefollowingsteps:
𝑖
1. ExtractevidencesetΔ =Φ(𝑇).
𝑖 𝑖
2. Evaluatethebasicadmissibilityindicator𝐼 foreveryevidenceitem.
𝑘
3. Applythepositive-evidencepromotiongate𝑏 anddividetheevidenceintoadmitted,held,andrejectedsubsets.
𝑘
4. Groupadmittedevidencebyrelationkeyandprovenanceroot.
5. Retrievethecurrentversionedstateforeachaffectedrelationkey.
6. Decayexistingprovenance-groupweightstotime𝑡𝑝.
𝑖
7. Mergeadmittedpositiveandnegativeevidenceintothecorrespondingprovenancegroups.
8. Recalculatepositiveandnegativesupportandindependent-groupcounts.
9. EvaluatelifecycleconditionsaccordingtothetransitionprecedenceinTable5.
10. Atomicallycommittheupdatedrelationrecordandappendtheevidencedecisiontotheaudittrail.
Forrequest-timeprocessing,thecomponentperformsthefollowingsteps:
1. Extractcandidateobjectreferencesandconstruct.
𝑖
2. Retrieveandtemporallynormalizethestateofeveryrelationkey.
3. Computeper-relationriskvaluesusingEq.(37).
4. Aggregatetherequest-levelriskusingEq.(40).
5. Producedecision𝑑 accordingtotheconfigureddecisionthresholdsandcold-startpolicy.
𝑖
6. Recordtherelationstatesandversionsusedforthedecisionsothattheresultremainsauditableafterlaterstate
updates.
Therequest-timeproceduredoesnotupdatepositiveauthorizationsupport.Thisrestrictionpreservesthetemporal
separation between decision and learning and prevents the current request from influencing its own authorization
assessment.
5.11. Computationalcomplexity
Let𝑚 𝑖 = |  𝑖| denotethenumberofobject-levelrelationkeysextractedfromrequest𝑄 𝑖 .Withahash-indexedor
key–value-basedstatestore,retrievingonerelationrecordhasexpectedcomplexity𝑂(1).Theexpectedrequest-time
lookupcomplexityistherefore
𝑂(𝑚). (57)
𝑖
Let 𝑔 denote the number of active provenance groups retained for relation key 𝐾. Recomputing positive and
𝐾
negativesupportdirectlyfromallactivegroupsrequires
Siqi Lin et al.: Preprintsubmittedtoarxiv Page 18 of 57

|     |     | Cross-Evidence | Authorization | State Learning |     |
| --- | --- | -------------- | ------------- | -------------- | --- |
(58)
| 𝑂(𝑔 | 𝐾 ) |     |     |     |     |
| --- | --- | --- | --- | --- | --- |
time.Updatingtherepresentativeweightofanexistingprovenancegrouprequiresexpected𝑂(1)timewhengroups
arehash-indexed.Consequently,theresponse-timecomplexityfortransaction𝑇 is
𝑖
| ⎛      | ⎞       |     |     |     |      |
| ------ | ------- | --- | --- | --- | ---- |
| ⎜      | ∑ ⎟     |     |     |     |      |
| 𝑂 ⎜|Δ | 𝑖|+ 𝑔 , |     |     |     | (59) |
𝐾 ⎟
| ⎜   | 𝐾∈upd ⎟ |     |     |     |     |
| --- | -------- | --- | --- | --- | --- |
| ⎝   | 𝑖 ⎠      |     |     |     |     |
whereupdisthesetofrelationkeysupdatedbythetransaction.
𝑖
Thestate-storespacerequirementis
( )
|     |  ∑    |     |     |     | (60) |
| --- | ------ | --- | --- | --- | ---- |
| 𝑂   | |+ 𝑔 , |     |     |     |      |
| 𝐾
𝐾∈
where  isthenumberofretainedauthorizationrelations.Provenancegroupswhoseweightshavedecayedbelow
| |
theretentionthresholdandwhoseauditretentionperiodshaveelapsedcanbecompactedorremoved.Thisboundsthe
activestaterequiredforonlinedecisionswhilepreservinglonger-termauditrecordsinseparatestorage.
5.12. Decisionandupdateproperties
Theonlineproceduresatisfiesfiveoperationalproperties.
Temporal isolation. Thedecisionforrequest𝑄 usesonlythestatecommittedbefore𝑡𝑞.Evidenceextractedfrom
𝑖 𝑖
| response𝑃 | canaffectonlysubsequentrequests. |     |     |     |     |
| --------- | -------------------------------- | --- | --- | --- | --- |
𝑖
Conservativemulti-objectaggregation. Ahigh-riskrelationcannotbehiddenbyotherlow-riskobjectreferences
inthesamerequestbecauserequestriskisaggregatedusingthemaximumrelationrisk.
Everystatechangeretainstheoriginatingevidence,provenancegroup,previousversion,
Auditablestatemutation.
resultingversion,andtransitioncondition.
Conflict-preservingupdates. Positiveevidencedoesnotoverwritenegativeevidence,andnegativeevidencedoes
notsilentlyerasepositivesupport.MaterialinconsistencyproducesaConflictedstate.
Concurrent-updatesafety. Versionedatomiccommitspreventlatertransactionsfromoverwritingstatechangesthat
werecommittedaftertheupdateprocedurebegan.
Thesepropertiesconnectthecross-evidencestatemodeltoruntimeauthorization-riskdecisions.Section6further
specifiesthemechanismsusedtoidentifycontaminationattempts,quarantineprovisionalevidence,rollbackaffected
support,andprocessobject-levelauthorizationevolution.
6. Poisoningdefenseandauthorizationevolution
6.1. Threatstoonlineauthorization-statelearning
Anonlineauthorizationlearnerderivesfuturedecisionsfrompreviouslyobservedtransactions.Thisdependency
creates a distinct attack surface: an adversary may attempt to cause unauthorized transactions to be incorporated as
positiveevidenceandtherebyreducetheriskassignedtosubsequentaccesses.
The protected application cannot be treated as an authoritative source of authorization evidence because the
applicationmayitselfcontaintheobject-levelauthorizationdefectunderanalysis.Inparticular,asuccessfulresponse
toanobject-specificrequestdoesnotprovethattherequesterwasauthorizedtoperformtheoperation.
Theproposeddefenseconsidersfiveobject-levelcontaminationpatterns.
| Siqi Lin et | al.: Preprintsubmittedtoarxiv |     |     |     | Page 19 of 57 |
| ----------- | ----------------------------- | --- | --- | --- | ------------- |

|     |     | Cross-Evidence | Authorization | State Learning |     |
| --- | --- | -------------- | ------------- | -------------- | --- |
Table 6
Object-level contamination indicators used by the positive evidence promotion gate.
| Indicator | Interpretation |     |     |     |     |
| --------- | -------------- | --- | --- | --- | --- |
ℎself
𝑘 Theevidenceoriginatesfromtheresponsetothesamedirectobject-specificoperationwhoseauthorization
relationwouldbepromoted.
ℎscope Theresponsescopeispublic,aggregate,cross-subject,orinsufficientlyspecifictotheobservedsubject.
𝑘
ℎdep
Theevidenceisstronglydependentonpreviouslyobservedevidencethroughthesameprovenancerootor
𝑘
tightlycoupledderivationchain.
ℎnov Theobjectrelationisnewlyobservedandlackspriorindependentcreation,assignment,orsubject-scoped
𝑘
evidence.
ℎalign
Theresourcetype,endpoint,objectidentifier,oractionalignmentisuncertainorinconsistentwithexisting
𝑘
evidence.
ℎconf Theevidencecontradictsreliablenegativeevidenceoranexistingrevocationrecordforthesamerelation.
𝑘
1. Self-validation.Atransactionattemptstouseitsownsuccessfulresponsetoestablishtheauthorizationrelation
requiredtojustifythesamerequest.
2. Repeatedcorrelatedevidence.Multipleobservationsderivedfromthesametransaction,response,collection,
orderivationrootarepresentedasiftheywereindependentconfirmation.
3. Public or aggregate exposure. Objects observed in public search results, recommendations, cross-subject
collections,orunscopedresponsesaretreatedincorrectlyassubject-specificauthorizationevidence.
4. Unsupported object injection. Previously unseen object references are introduced through successful direct
operationswithoutindependentcreation,assignment,subject-scopedcollection,orothercorroboratingevidence.
5. Stalerelationretention.Previouslyvalidauthorizationevidenceremainseffectiveafterobjecttransfer,access
revocation,temporary-accessexpiration,orotherobservableobject-levelauthorizationchanges.
These patterns concern the evidential status of a specific subject–resource–object–action relation. The method
assumesthatthesubjectbindingsuppliedbytheapplicationorgatewayistrustedinputanddoesnotinferormodify
identityattributes,rolemembership,orprivilegelevels.
6.2. Contaminationindicators
Forpositiveevidenceitem𝜀 ,thecontamination-indicatorvectorisdefinedas
𝑘
|     | ⟨   |     | ⟩   |     |     |
| --- | --- | --- | --- | --- | --- |
ℎself,ℎscope,ℎdep,ℎnov,ℎalign,ℎconf
| 𝐡 = |       |       | ,   |     | (61) |
| --- | ----- | ----- | --- | --- | ---- |
| 𝑘   | 𝑘 𝑘 𝑘 | 𝑘 𝑘 𝑘 |     |     |      |
whereeachcomponentbelongsto[0,1].
Theindicatorcomponentshavethefollowingmeanings.
Theself-validationindicatorisdefinedconservativelyas
{
|       | 1, 𝑧 =DirectOperation | ∧   | 𝐾 ∈, |     |      |
| ----- | --------------------- | --- | ----- | --- | ---- |
| ℎself | 𝑘                     |     | 𝑘 𝑖   |     | (62) |
=
| 𝑘   | 0, otherwise, |     |     |     |     |
| --- | ------------- | --- | --- | --- | --- |
where isthesetofrelationkeysevaluatedforrequest𝑄.Thus,adirectsuccessfulresponsecanberetainedas
|     | 𝑖   |     |     | 𝑖   |     |
| --- | --- | --- | --- | --- | --- |
provisionalevidencebutcannotindependentlyvalidatetherequestthatgeneratedit.
Thescopeindicatorisderivedfromthesource-specificitycoefficient:
| ℎscope | =1−𝜎 . |     |     |     | (63) |
| ------ | ------ | --- | --- | --- | ---- |
| 𝑘      | 𝑘      |     |     |     |      |
Thealignmentindicatorissimilarlydefinedas
| ℎalign      | =1−𝜉 .                        |     |     |     | (64)          |
| ----------- | ----------------------------- | --- | --- | --- | ------------- |
| 𝑘           | 𝑘                             |     |     |     |               |
| Siqi Lin et | al.: Preprintsubmittedtoarxiv |     |     |     | Page 20 of 57 |

|     |     |     | Cross-Evidence | Authorization | State Learning |     |     |
| --- | --- | --- | -------------- | ------------- | -------------- | --- | --- |
Theprovenance-dependenceindicatoris
| ℎdep |       | (        | )   |     |     |     | (65) |
| ---- | ----- | -------- | --- | --- | --- | --- | ---- |
|      | = max | dep 𝜋 ,𝜋 | ,   |     |     |     |      |
| 𝑘    | 𝑗∈   | 𝑘        | 𝑗   |     |     |     |      |
𝜀 𝑡−(𝐾 𝑘)
𝑘
where
|     | ( )         |     |     |     |     |     | (66) |
| --- | ----------- | --- | --- | --- | --- | --- | ---- |
| dep | 𝜋 ,𝜋 ∈[0,1] |     |     |     |     |     |      |
𝑘 𝑗
measuresthederivationaldependencebetweentwoprovenancedescriptors.Evidencesharingthesameprovenance
roothasdependenceone.
Let
|         |            | [        | ]   |     |     |     |      |
| ------- | ---------- | -------- | --- | --- | --- | --- | ---- |
|         |            | 𝑛+(𝐾     |     |     |     |     | (67) |
| prior(𝐾 | 𝑘 ,𝑡 𝑘 )=𝕀 | 𝑡− 𝑘 )>0 |     |     |     |     |      |
𝑘
indicatewhetherrelation𝐾 alreadyhasanindependentlycorroboratedpositiveprovenancegroup.Thenovelty
𝑘
indicatoris
| ℎnov |            |           |     |     |     |     | (68) |
| ---- | ---------- | --------- | --- | --- | --- | --- | ---- |
|      | =1−prior(𝐾 | 𝑘 ,𝑡 𝑘 ). |     |     |     |     |      |
𝑘
Forevidenceproducedbyanexplicitobject-creationorassignmenttransaction,ℎnov maybesettozerobecause
𝑘
thecreationorassignmenteventitselfexplainstheappearanceofthenewobjectrelation.
Thecontradictionindicatorisdefinedas
|        | {        |             | }   |     |     |     |      |
| ------ | -------- | ----------- | --- | --- | --- | --- | ---- |
| ℎc onf | =max 𝑐 − | (𝐾 ),𝑅 𝑡−(𝐾 | ) , |     |     |     | (69) |
|        | 𝑡        | − 𝑘         | 𝑘   |     |     |     |      |
| 𝑘      |          | 𝑘           | 𝑘   |     |     |     |      |
where𝑅(𝐾)∈{0,1}indicateswhetheratrustedobject-levelrevocationrecordisactiveforrelationkey𝐾.
𝑡
6.3. Contaminationscoreandpromotiongate
| Theaggregatecontaminationscoreofpositiveevidenceitem𝜀 |     |     |     |     | is  |     |     |
| ----------------------------------------------------- | --- | --- | --- | --- | --- | --- | --- |
𝑘
|     | ∏(  | )   |     |     |     |     |     |
| --- | --- | --- | --- | --- | --- | --- | --- |
ℎ𝑗
| 𝜒   | =1− 1−𝑤 |     | ,   |     |     |     | (70) |
| --- | ------- | --- | --- | --- | --- | --- | ---- |
| 𝑘   |         | 𝑗 𝑘 |     |     |     |     |      |
𝑗∈
where
|  ={self,scope,dep,nov,align,conf}, |                                            |     |     |     |     |     | (71) |
| ----------------------------------- | ------------------------------------------ | --- | --- | --- | --- | --- | ---- |
| and𝑤                                | ∈[0,1]controlsthecontributionofindicator𝑗. |     |     |     |     |     |      |
𝑗
Themultiplicative-complementformpreservesthescorein[0,1]andallowsseveralmoderateindicatorstoproduce
ahighaggregatecontaminationscore.Asingleindicatorwithvaluezerodoesnotremovetheeffectoftheremaining
indicators.
Thepositive-evidencepromotiongateis
{
|     | 1, 𝜒 <𝜃    | ∧    | ℎs elf <1 ∧ | 𝑅 (𝐾 )=0, |     |     |      |
| --- | ---------- | ---- | ----------- | --------- | --- | --- | ---- |
|     | 𝑘          | hold |             | 𝑡− 𝑘      |     |     |      |
| 𝑏 = |            |      | 𝑘           | 𝑘         |     |     | (72) |
| 𝑘   | otherwise, |      |             |           |     |     |      |
0,
where𝜃 isthemaximumcontaminationscorepermittedforimmediateadmission.
hold
| Siqi Lin et | al.: Preprintsubmittedtoarxiv |     |     |     |     | Page | 21 of 57 |
| ----------- | ----------------------------- | --- | --- | --- | --- | ---- | -------- |

|     |     |     |     | Cross-Evidence | Authorization | State Learning |     |     |
| --- | --- | --- | --- | -------------- | ------------- | -------------- | --- | --- |
Equation(72)givesabsoluteprioritytotwoconditions.First,evidenceproducedbythecurrentdirectoperation
cannotindependentlypromoteitsownauthorizationrelation.Second,ordinarypositiveobservationscannotoverride
anactivetrustedrevocationrecord.
A positive evidence item satisfying 𝐼 = 1 but 𝑏 = 0 is placed in the held set defined in Eq. (45). Holding
|     |     |     |     | 𝑘   | 𝑘   |     |     |     |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
is different from rejection: the evidence remains traceable and may later be released if independent corroboration
resolvesthecontaminationindicators.
Negativeandambiguousevidencearenotinterpretedthroughthesamepositivepromotiongate.Negativeevidence
isevaluatedaccordingtoitsspecificity,credibility,provenanceindependence,andrevocationsemantics.Ambiguous
evidenceremainsnon-promotional.
6.4. Held-evidencequarantine
Aheldevidencerecordisrepresentedas
|     | ⟨     | ,𝑡hold,𝑡exp,𝜁 |     | ⟩   |     |     |     | (73) |
| --- | ----- | ------------- | --- | --- | --- | --- | --- | ---- |
|     | 𝐻 = 𝜀 | ,𝜒 ,𝐡         |     | ,   |     |     |     |      |
|     | 𝑘     | 𝑘 𝑘 𝑘         | 𝑘 𝑘 | 𝑘   |     |     |     |      |
where𝑡holdisthequarantinetime,𝑡expisthehold-expirationtime,and𝜁 isthereleasestatus.
𝑘
|     | 𝑘   |     |     | 𝑘   |     |     |     |     |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
Thereleasestatusbelongsto
(74)
𝜁 𝑘 ∈{Pending,Released,Rejected,Expired}.
Heldpositiveevidencedoesnotcontributeto𝑐+(𝐾 )or𝑛+(𝐾 )whileitsstatusisPending.Itmaybereleasedonly
|     |     |     |     |     | 𝑡 𝑘 𝑡 | 𝑘   |     |     |
| --- | --- | --- | --- | --- | ----- | --- | --- | --- |
whenatleastoneofthefollowingobject-levelcorroborationconditionsissatisfied:
1. aprovenance-independentobject-creationorassignmenteventsupportsthesamerelation;
2. thesameobject–actionrelationappearsinaprovenance-independentsubject-scopedsource;
3. multipleindependentevidencegroupssatisfytheconfiguredreleasecredibilityandsupportthresholds;
4. atrustedobject-levelreauthorizationeventexplicitlyrestorestherelation.
Let
|     |          | {   |        |         | }   |     |     |      |
| --- | -------- | --- | ------ | ------- | --- | --- | --- | ---- |
|     | new(𝑡)= | 𝐺∈ | ∣𝐺≁𝑔(𝜋 | ), 𝑡 >𝑡 |     |     |     | (75) |
|     |          |     | 𝐾 ,𝑡   | 𝑘 𝐺     | 𝑘   |     |     |      |
|     | 𝑘        |     | 𝑘      |         |     |     |     |      |
denotetheprovenance-independentgroupsobservedafterevidenceitem𝜀 washeld.
𝑘
Theevidencemaybereleasedwhen
|     | |{                |     |     | }|≥𝑚      |     |     |     |      |
| --- | ----------------- | --- | --- | --------- | --- | --- | --- | ---- |
|     | 𝐺∈new(𝑡)∣𝜔+(𝑡)≥𝜃 |     |     |           |     |     |     | (76) |
|     | | 𝑘               |     | 𝐺   | rel | rel |     |     |     |      |
|     | |                 |     |     | |         |     |     |     |      |
and
|     | 𝑐−(𝐾 )<𝜃 | ,   | 𝑅(𝐾 | )=0, |     |     |     | (77) |
| --- | -------- | --- | --- | ---- | --- | --- | --- | ---- |
|     | 𝑘        | neg | 𝑡   | 𝑘    |     |     |     |      |
𝑡
where𝜃 istheminimumcredibilityofareleasegroupand𝑚 istherequirednumberofindependentgroups.
|     | rel |     |     |     |     | rel |     |     |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
When released, the original evidence timestamp 𝑡 is retained. Therefore, delayed release does not make old
𝑘
evidenceappearnewlyobservedanddoesnotbypasstemporaldecay.
Apendingevidenceitemexpireswhen
|     | 𝑡≥𝑡exp |     |     |     |     |     |     | (78) |
| --- | ------ | --- | --- | --- | --- | --- | --- | ---- |
𝑘
withoutsatisfyingthereleasecondition.Expiredheldevidenceremainsintheauditrecordbutcannotsubsequently
contributetoauthorizationsupportunlessitisobservedagainasanewevidenceitem.
| Siqi | Lin et al.: Preprintsubmittedtoarxiv |     |     |     |     |     | Page | 22 of 57 |
| ---- | ------------------------------------ | --- | --- | --- | --- | --- | ---- | -------- |

|     |     |     | Cross-Evidence | Authorization | State Learning |     |     |     |
| --- | --- | --- | -------------- | ------------- | -------------- | --- | --- | --- |
6.5. Provenance-basedrollback
Evidence that was initially admitted may later be determined to be contaminated. For example, an endpoint
previouslyinterpretedassubject-scopedmaybeidentifiedaspublic,orseveralapparentlyindependentobservations
maylaterbelinkedtothesamederivationroot.
Eachadmittedevidenceitemandprovenancegroupthereforehasanactivityflag
| 𝑎ev | ∈{0,1}, | 𝑎grp ∈{0,1}. |     |     |     |     |     | (79) |
| --- | ------- | ------------ | --- | --- | --- | --- | --- | ---- |
| 𝑘   |         | 𝐺            |     |     |     |     |     |      |
Inactiveevidenceremainsauditablebutisexcludedfromsupportaggregation.Theactiveprovenance-groupsetis
| act | { 𝐺∈ | ∣𝑎grp | }   |     |     |     |     | (80) |
| ---- | ----- | ----- | --- | --- | --- | --- | --- | ---- |
|      | =     | =1    | .   |     |     |     |     |      |
| 𝐾,𝑡  |       | 𝐾,𝑡 𝐺 |     |     |     |     |     |      |
Whenprovenanceroot𝐺∗isinvalidated,rollbacksets
| 𝑎grp |     |     |     |     |     |     |     | (81) |
| ---- | --- | --- | --- | --- | --- | --- | --- | ---- |
←0
𝐺∗
andrecomputes
|          |     | ∏ ( 1−𝜔+(𝑡) | )   |     |     |     |     |      |
| -------- | --- | ----------- | --- | --- | --- | --- | --- | ---- |
| 𝑐+(𝐾)=1− |     |             | ,   |     |     |     |     | (82) |
| 𝑡        |     |             | 𝐺   |     |     |     |     |      |
𝐺∈act
𝐾,𝑡
|          |     | ∏ (     | )   |     |     |     |     |      |
| -------- | --- | ------- | --- | --- | --- | --- | --- | ---- |
| 𝑐−(𝐾)=1− |     | 1−𝜔−(𝑡) | .   |     |     |     |     | (83) |
| 𝑡        |     |         | 𝐺   |     |     |     |     |      |
𝐺∈act
𝐾,𝑡
Thelifecyclestateisthenre-evaluatedaccordingtothetransitionprecedenceinTable5.
Let
| (𝐺∗)= | { 𝐾 | ∣𝐺∗ ∈ } |     |     |     |     |     | (84) |
| ------ | --- | -------- | --- | --- | --- | --- | --- | ---- |
𝐾,𝑡
denotethesetofauthorizationrelationswhosesupportdependsonprovenancegroup𝐺∗.Rollbackisappliedto
everyrelationin(𝐺∗).
ArelationpreviouslyintheConfirmedstatemaybecomeCandidate,Unknown,orConflictedafterrollback.Itdoes
notremainconfirmedmerelybecauseitwasconfirmedbeforethecontaminatedevidencewasidentified.
Arollbackrecordcontains
| 𝐵   | =⟨ 𝐺∗,(𝐺∗),𝑡 | ,reason | ,before ,after | ,   |     |     |     | (85) |
| --- | ------------- | ------- | -------------- | --- | --- | --- | --- | ---- |
| 𝓁   |               | 𝓁       | 𝓁 𝓁            | 𝓁⟩  |     |     |     |      |
whichpreservestheinvalidatedprovenanceroot,affectedrelations,rollbacktime,reason,andstateversionsbefore
andaftercorrection.
6.6. Explicitrevocation
Anexplicitrevocationeventisrepresentedas
|     | ⟨ ,𝑡event,𝑞rev,𝜋rev⟩ |     |     |     |     |     |     | (86) |
| --- | -------------------- | --- | --- | --- | --- | --- | --- | ---- |
| 𝑉 = | 𝐾                    |     | ,   |     |     |     |     |      |
| 𝓁   | 𝓁 𝓁                  | 𝓁 𝓁 |     |     |     |     |     |      |
where𝐾 istheaffectedauthorizationrelation,𝑡event istheeventtime,𝑞rev ∈ [0,1]istherevocationcredibility,
𝓁
| and𝜋revistherevocationprovenance. |     |     |     | 𝓁   |     | 𝓁   |     |     |
| --------------------------------- | --- | --- | --- | --- | --- | --- | --- | --- |
𝓁
Arevocationeventistreatedastrustedwhen
| Siqi Lin et | al.: Preprintsubmittedtoarxiv |     |     |     |     |     | Page | 23 of 57 |
| ----------- | ----------------------------- | --- | --- | --- | --- | --- | ---- | -------- |

|      |           | Cross-Evidence | Authorization | State Learning |     |      |
| ---- | --------- | -------------- | ------------- | -------------- | --- | ---- |
| 𝑞rev | ≥𝜃trusted |                |               |                |     | (87) |
| 𝓁    | rev       |                |               |                |     |      |
anditsobservablesemanticsidentifytheaffectedresource,object,subject,andactionwithsufficientspecificity.
Whenadmitted,theeventsets
| 𝑅      | (𝐾 )=1 |     |     |     |     | (88) |
| ------ | ------ | --- | --- | --- | --- | ---- |
| 𝑡event | 𝓁      |     |     |     |     |      |
𝓁
andtransitionsthecorrespondingrelationtoRevoked.Previouslyaccumulatedpositivesupportisretainedforaudit
butismarkedassupersededbytherevocationevent.
Ordinary successful accesses observed after revocation are held rather than admitted as positive support. This
rulepreventsanapplicationthatcontinuestoallowunauthorizedoperationsfromautomaticallyundoingtheexternal
revocationstate.
Revocationmaybeaction-specific.Forexample,observableevidencemayinvalidateupdateordeleteauthorization
without invalidating read authorization. The affected action set must therefore be determined from the revocation
semanticsratherthanexpandedautomaticallytoallactionsassociatedwiththeobject.
6.7. Evidence-basedrevocation
An explicit revocation signal may not always be externally visible. The model therefore also supports evidence-
basedrevocationthroughindependentnegativeobservations.
| Relation𝐾 | satisfiestheevidence-basedrevocationconditionwhen |         |           |     |     |      |
| --------- | ------------------------------------------------- | ------- | --------- | --- | --- | ---- |
| 𝑐−(𝐾)≥𝜃   | ∧                                                 | 𝑛−(𝐾)≥𝑚 | ∧ 𝑐+(𝐾)<𝜃 | ,   |     | (89) |
| 𝑡         | rev                                               | 𝑡 rev   | 𝑡         | pos |     |      |
orwhenthecorrespondingconditioninEq.(29)ismetaccordingtotheconfiguredtransitionprecedence.
Whenreliablepositiveandnegativeevidenceremainsimultaneouslystrong,theresultingstateisConflictedrather
thanRevoked.Thispreservesobservabledisagreementandavoidssilentlydiscardingestablishedpositiveevidence.
Evidence-basedrevocationisintentionallymoreconservativethantrustedexplicitrevocationbecauseanobject-
specificdenialcanresultfromtransientapplicationerrors,incompleteworkflows,ortemporarybusinessconditions.
Itthereforerequiresindependentnegativeprovenancegroupsandconfigurablepersistence.
6.8. Objecttransferandreassignment
Anobjecttransferchangesthesubject-specificauthorizationrelationassociatedwithanobject.Let𝑢 denotethe
old
previouslysupportedsubjectand𝑢 denotethesubjectappearinginareliablereassignmenttransaction.
new
Theoldandnewrelationkeysare
| 𝐾   | =⟨ 𝜂,𝑢 ,𝑟,𝑜,𝑎 | ,   |     |     |     | (90) |
| --- | ------------- | --- | --- | --- | --- | ---- |
| old | old           | ⟩   |     |     |     |      |
| 𝐾   | =⟨ 𝜂,𝑢 ,𝑟,𝑜,𝑎 | .   |     |     |     | (91) |
| new | new           | ⟩   |     |     |     |      |
Asufficientlycredibletransfereventactivatesarevocationorexpirationtransitionfor𝐾 .Itmaysimultaneously
old
| producepositivecandidateevidencefor𝐾 |     |     | .   |     |     |     |
| ------------------------------------ | --- | --- | --- | --- | --- | --- |
new
However,thetransfereventdoesnotautomaticallyestablishallactionsforthenewsubject.Evidenceisprojected
only to actions explicitly supported by the observable transfer semantics and the action-compatibility function in
Eq.(16).
For example, evidence that an object is assigned to a new subject may support object visibility or a designated
management action but does not automatically confirm export, deletion, or approval authorization. Each affected
object–actionrelationremainssubjecttotheordinaryconfirmationandindependencerequirements.
Themodeldoesnotinferorganizationalrolechangesorprivilegehierarchiesfromthetransfer.Itupdatesonlythe
directlyobservableobject-levelrelationsassociatedwiththetransferredobject.
| Siqi Lin et | al.: Preprintsubmittedtoarxiv |     |     |     | Page | 24 of 57 |
| ----------- | ----------------------------- | --- | --- | --- | ---- | -------- |

|     |     | Cross-Evidence | Authorization | State Learning |     |
| --- | --- | -------------- | ------------- | -------------- | --- |
6.9. Expirationandtemporalinvalidation
Authorization evidence may becomestale even when no explicit revocation event isobserved. Foreach relation
key𝐾,let𝜏+(𝐾)denotethemostrecenttimeatwhichadmissiblepositiveevidencerefreshedtherelation.
Therelationreachestemporalexpirationwhen
| 𝑡−𝜏+(𝐾)≥Δ | (𝐾) |     |     |     | (92) |
| --------- | --- | --- | --- | --- | ---- |
life
orwhenevidencedecayreducesitspositivesupportbelowtheexpirationthreshold:
| 𝑐+(𝐾)<𝜃 |     |     |     |     | (93) |
| ------- | --- | --- | --- | --- | ---- |
.
| 𝑡   | exp |     |     |     |     |
| --- | --- | --- | --- | --- | --- |
A relation in the Expired state is not equivalent to a revoked relation. Expiration indicates that the runtime
componentnolongerhassufficientlyrecentevidence,whereasrevocationrepresentsstrongevidencethatthepreviously
supportedrelationshouldnolongerbeused.
NewadmissibleevidencemayreturnanexpiredrelationtoCandidateandlatertoConfirmed.Bycontrast,anactive
revocationrecordrequiresexplicitreauthorizationbeforeordinarypositiveevidencecanrestoretherelation.
Different evidence sources may use different lifetimes and decay coefficients. Object-creation or assignment
evidence may retain validity longer than a single direct operation, while temporary-access evidence may require a
shortlifetime.
6.10. Object-levelreauthorization
A revoked relation can be restored only through an object-level reauthorization event whose provenance is
independentoftheevidencethatcausedthepreviousrevocation.
Areauthorizationeventisrepresentedas
⟨ ,𝑡event,𝑞reauth,𝜋reauth⟩
| 𝑈   | = 𝐾 | .   |     |     | (94) |
| --- | --- | --- | --- | --- | ---- |
| 𝓁   | 𝓁 𝓁 | 𝓁 𝓁 |     |     |      |
Theeventisadmissiblewhen
| 𝑞reauth | ≥𝜃  | 𝜋reauth ≁𝜋rev, |     |     | (95) |
| ------- | --- | -------------- | --- | --- | ---- |
∧
| 𝓁   | reauth | 𝓁 𝓁 |     |     |     |
| --- | ------ | --- | --- | --- | --- |
where𝜋revistheprovenanceoftheactiverevocationrecord.
𝓁
Uponvalidreauthorization,therevocationrecordisclosed:
| 𝑅(𝐾 | )←0. |     |     |     | (96) |
| --- | ---- | --- | --- | --- | ---- |
| 𝑡   | 𝓁    |     |     |     |      |
TherelationthenentersCandidateunlessthereauthorizationeventitselfsatisfiesaconfiguredtrustedconfirmation
rule.Ordinarysuccessfulobjectoperationsobservedafterrevocationdonotqualifyasreauthorizationbecausethey
maybemanifestationsofthesameauthorizationdefect.
Reauthorizationremainsaction-specific.Restoringoneactiondoesnotimplicitlyrestoreotheractionsonthesame
object.
6.11. Orderingoflifecycleevents
Revocation,transfer,expiration,reauthorization,andordinarytransactionevidencemaybeobservedoutoforder.
Eachlifecycleeventthereforeincludesaneventtimeandaprocessingtime.
Let𝑡event denotethetimeatwhichlifecycleevent𝓁 occurredand𝑡proc denotethetimeatwhichitwasprocessed.
| 𝓁   |     |     |     | 𝓁   |     |
| --- | --- | --- | --- | --- | --- |
Eventorderingisdeterminedprimarilyby𝑡event.
𝓁
| Alifecycleeventisstalewithrespecttorelationkey𝐾 |                               |     | when |     |               |
| ----------------------------------------------- | ----------------------------- | --- | ---- | --- | ------------- |
| 𝑡event                                          | <𝜏 (𝐾)                        |     |      |     | (97)          |
| 𝓁                                               | life                          |     |      |     |               |
| Siqi Lin et                                     | al.: Preprintsubmittedtoarxiv |     |      |     | Page 25 of 57 |

Cross-Evidence Authorization State Learning
anditdoesnotcarryhigher-prioritytrustedsemanticsthanthecurrentlifecyclerecord.Here,𝜏 (𝐾)istheevent
life
timeofthemostrecentacceptedrevocation,transfer,orreauthorizationevent.
Astaleordinarypositiveobservationcannotoverwriteanewerrevocation.Similarly,adelayedrevocationevent
whoseeventtimeprecedesalatertrustedreauthorizationisretainedforauditbutdoesnotreactivatetherevokedstate.
Wheneventtimesareunavailableorunreliable,themethodusesprocessingorderconservativelyandassignsthe
resultingrelationtoConflictedwhenincompatiblehigh-credibilitylifecycleeventscannotbeorderedreliably.
6.12. Boundedcontaminationinfluence
Theprovenanceandpromotionmechanismslimittheeffectofcontaminatingtransactions.
Single-transaction bound. A single transaction contributes to at most one representative positive and one repre-
sentativenegativeweightperrelationandprovenancegroup.Repeatingidentifierswithinthesameresponsetherefore
cannotincreasetheindependent-groupcount.
Self-validation exclusion. A direct operation response associated with the current request has ℎself = 1 and
𝑘
cannotpasstheimmediatepromotiongate.Itmayremainheld,butitcannotconfirmthesamerelationwithoutlater
independentcorroboration.
Public-sourceexclusion. Evidencefromasourcewithinsufficientsubjectspecificityhasahighscopeindicatorand
cannotindependentlyconfirmsubject-specificauthorization.
Revocationpriority. Anactivetrustedrevocationrecordpreventsordinarypositivetransactionsfromrestoringthe
relation.
Rollbackcompleteness. Invalidatingprovenanceroot𝐺∗ causeseveryrelationin(𝐺∗)toberecomputedwithout
theaffectedgroup.
Theseboundsdonotguaranteethatallauthorizationevidenceiscorrect.Theyensurethatcommonlyobservable
contamination patterns cannot silently and irreversibly promote authorization states through unlimited repeated
observations.
6.13. Defenseprocessingprocedure
Foreachpositiveevidenceitem𝜀 ,thedefenseprocedureperformsthefollowingoperations:
𝑘
1. computecontaminationindicators𝐡 ;
𝑘
2. computeaggregatecontaminationscore𝜒 ;
𝑘
3. evaluatethepromotiongate𝑏 ;
𝑘
4. admit,hold,orrejecttheevidenceaccordingtoEqs.(15),(46),and(72);
5. createaquarantinerecordforheldevidence;
6. periodicallyorevent-triggeredlyevaluateindependentcorroborationforpendingheldevidence;
7. release,reject,orexpireheldevidenceaccordingtoitscorroborationandlifetime;
8. invalidateaffectedprovenancegroupswhencontaminationisconfirmedandrecomputedependentauthorization
relations.
Foreachlifecycleevent,theprocedureperformsthefollowingoperations:
1. identifytheaffectedresource–object–actionrelations;
2. evaluateeventcredibility,specificity,provenance,andeventtime;
3. comparetheeventwiththecurrentlifecyclerecord;
4. applyrevocation,transfer,expiration,orreauthorizationsemantics;
5. atomicallycommittheresultingrelationstatesandappendthelifecycleeventtotheaudittrail.
Thedefensemechanismspreservethesamerelationkeyusedthroughouttheauthorization-statemodel.Theydo
notintroduceseparateidentity,role,ororganizationalprivilegestates.
Siqi Lin et al.: Preprintsubmittedtoarxiv Page 26 of 57

Cross-Evidence Authorization State Learning
Table 7
Main components of the Python prototype.
Component Implementation Responsibility
Requestparser FastAPIrequesthandlersand Extractsthetrustedsubjectcontext,tenant,resourceidentifiers,
configurableextractionrules endpoint,andactionclass.
Transactionprocessor HTTPXasynchronousclient Forwardsrequests,receivesupstreamresponses,andcorrelates
andtransactionidentifiers eachresponsewithitsoriginatingrequest.
Cross-evidencelearner Pythonclassesand Evaluatesevidencequality,polarity,provenancedependence,
dictionary-basedprovenance temporalweight,andpositive-evidencepromotionconditions.
groups
Authorizationstate In-memorydictionariesand Maintainsrelationrecords,lifecyclestates,heldevidence,
manager threadsynchronization revocationrecords,androllbackdependencies.
Runtimeriskdetector State-dependentriskcalculation Aggregatesobject-levelrisksandproducesAllow,Review,or
Blockdecisions.
6.14. Defenseproperties
Theproposeddefenseprovidessixprincipalproperties.
Non-self-validatinglearning. Asuccessfuldirectoperationcannotimmediatelyconfirmtheauthorizationrelation
requiredforthatoperation.
Dependence-awarecorroboration. Repeatedobservationssharingthesamederivationrootdonotsatisfyindepen-
dentevidencerequirements.
Quarantined uncertainty. Potentially useful but contamination-prone evidence is held rather than being treated
immediatelyaseithertrustedsupportorpermanentrejection.
Reversiblelearning. Admittedevidenceremainsconnectedtoitsprovenance,allowingaffectedauthorizationstates
toberecomputedwhenasourceisinvalidated.
Lifecycle precedence. Trustedrevocation,reauthorization,transfer,andexpirationeventsareprocessedaccording
toexplicittemporalandsemanticprecedence.
Action-boundedevolution. Changestooneobject-levelactiondonotautomaticallymodifyotheractionsassociated
withthesameobject.
These properties complete the state-learning and defense model. The following section describes the prototype
implementationandtheruntimemechanismsusedtorealizetheproposedprocedures.
7. PrototypeImplementation
7.1. PrototypeArchitecture
A lightweight prototype was implemented to validate the proposed cross-evidence authorization state learning
method.TheprototypeiswritteninPythonandadoptsasingle-processreverse-proxyarchitecture.Itsimplementation
objective is to realize the request-time risk assessment and response-time evidence-learning workflow described in
Sections3–6,ratherthantoreproduceacompleteproduction-gradeWebapplicationfirewall.
The prototype contains five logical components: request parsing, request–response processing, cross-evidence
learning,authorizationstatemanagement,andruntimeriskdetection.Thesecomponentsareimplementedasmodules
withinonePythonapplicationandshareanin-memoryauthorization-statestore.FastAPIprovidestheHTTPinterface,
whileHTTPXforwardsrequeststotheupstreamapplication.TheimplementationdoesnotrequireRedis,arelational
database,orindependentlydeployedservices.
Table7summarizestheimplementationmapping.
TheprototypewasexecutedwithPython3.13.5,FastAPI0.128.2,andHTTPX0.28.1.Theauthorizationstateis
maintainedinprocessmemoryusingPythondictionaries.Evidenceandstate-transitioneventsareexportedasJSON
Siqi Lin et al.: Preprintsubmittedtoarxiv Page 27 of 57

Cross-Evidence Authorization State Learning
Table 8
Default HTTP method to action mapping in the prototype.
HTTPmethod Actionclass
GET read
POST create
PUT,PATCH update
DELETE delete
Otherconfiguredmethods other
Lines(JSONL),whilerequest-levellabelsandpredictionresultsareexportedasCSVfilesforsubsequentanalysis.This
arrangementkeepstheexperimentalimplementationreproduciblewithoutintroducinganexternalstorageservice.
Theproxyispositionedatanobservationpointwhereapplication-layerHTTPrequestsandresponsesareavailable.
Thetargetapplicationremainsunchanged.Inthecontrolledimplementation,anupstreamauthenticationcomponent
suppliesthesubjectcontextthroughtheX-Authenticated-Userheader,andthetenantcontextissuppliedthrough
X-Tenant. These headers are treated as trusted context only when inserted by the observation environment. A real
deployment must remove client-supplied copies and inject the values after authentication; otherwise, the subject
bindingassumptioninSection3.4wouldnothold.
The processing sequence follows the temporal separation defined in Section 5. The proxy first extracts relation
keysandevaluatesthestateavailablebeforethecurrentrequest.Iftherequestisforwarded,theupstreamresponseis
subsequentlycorrelatedwiththerequestandprocessedbytheevidencelearner.Evidenceobtainedfromtheresponse
isthereforeunavailabletothedecisionthatprecededthatresponse.
7.2. Request–ResponseProcessing
The request parser extracts the information required to construct the relation keys in Eq. (31). In the current
prototype, document identifiers can be obtained from configured URI path patterns, query parameters, and JSON
request-body fields. The configured field names include object_id, document_id, and resource_id; batch
identifiers can be supplied through object_ids and document_ids. Generic fields such as id are not interpreted
as object identifiers without an application-specific mapping, since they may represent users, sessions, or unrelated
entities.
The current adapter uses document as its resource class. Additional resource classes can be introduced through
routeandfieldmappingswithoutchangingtheauthorization-statemodel.TheHTTPmethodismappedtoanaction
classusingthedefaultmappingshowninTable8.Application-specificoperations,suchasexportorapproval,require
explicitendpointmappingsandarenotautomaticallymergedwithreadorupdateoperations.
For each incoming request, the proxy generates a unique transaction identifier. The identifier is retained during
upstream forwarding and response processing, thereby providing an explicit correlation reference for the resulting
transaction.Whenarequestcontainsmultipleobjectidentifiers,theparserconstructsonerelationkeyforeachidentifier
whileretainingthecommontransactioncontext.
Beforeforwarding,theproxyretrievesthecurrentstateofeachrelationkeyandinvokestheriskdetector.Arequest
classifiedasBlockisrejectedlocallywithanHTTP403response.ArequestclassifiedasReviewisforwardedinthe
initialmonitoringconfigurationandismarkedwiththeruntimedecisionandriskvalueintheresponseheaders.An
Allowrequestisforwardedwithoutadditionalintervention.Thisdistinctionpermitsthesamelearningcomponentto
beevaluatedinobservationandenforcementconfigurations.
Afterreceivingtheupstreamresponse,thetransactionprocessorextractstheavailableprotocol-levelinformation
andappliesconfiguredresponse-semanticrules.AsuccessfulHTTPstatuscodeisnotconsideredsufficientevidence
ofauthorization.Inparticular,asuccessfuldirectobjectoperationisrepresentedasprovisionalpositiveevidenceand
ispassedtothecontaminationgateasadirectoperationobservation.
The current HTTP adapter implements two principal response extraction paths. First, successful responses to
object-specific operations generate direct-operation evidence for the corresponding subject–resource–object–action
keys.Second,aconfiguredsubject-scopedcollectionendpoint,representedby/api/me/documentsinthecontrolled
implementation, generates collection evidence for the returned object identifiers. The latter is associated with the
subjectcontextoftherequestandisassignedaseparateprovenancerootforeachreturnedobject.Object-assignment,
Siqi Lin et al.: Preprintsubmittedtoarxiv Page 28 of 57

Cross-Evidence Authorization State Learning
creation, explicit revocation, and reauthorization events use the same evidence interface and can be supplied by
application-specificresponsemappingsorcontrolledexperimentaleventgenerators.
Responsesgeneratedlocallybytheproxyareexcludedfromevidenceextraction.Thispreventsalocallygenerated
blockingresponsefrombeinginterpretedasanobservationofthetargetapplication’sauthorizationbehavior.Similarly,
transactionsforwhichthesubjectbinding,objectextraction,orrequest–responsecorrelationisinsufficientareretained
fordiagnosticpurposesbutdonotpromoteauthorizationstates.
7.3. Cross-EvidenceLearningEngine
Thecross-evidencelearningengineimplementstheevidencerepresentationandaggregationproceduresdefinedin
Section4.EachevidenceitemisrepresentedbyaPythondataobjectcontainingthetenant,subject,resourcetype,object
identifier,action,sourceclass,polarity,credibilityvalue,observationtimestamp,andprovenanceroot.Additionalflags
identifydirectoperations,public-scopeobservations,explicitrevocation,andexplicitreauthorization.
EvidencequalityisfirstcalculatedusingthegeometricaggregationinEq.(12).Theprototypeusesequalexponents
of0.25forthefourcredibilityfactors;correlationandextractionconfidencearesuppliedbythetransactioncorrelator
and parser, while source specificity and action compatibility are assigned by the configured evidence and action
mappings.Theminimumadmissibilitythresholdissetto0.60.Evidencebelowthisthresholdisrejectedfromsupport
aggregation but remains identifiable in the experimental audit trail. For admitted evidence, the learner calculates
positiveandnegativesupportseparatelyandgroupsobservationsbytheirprovenanceroot.
Withineachprovenancegroup,themaximumeffectivepositiveweightandmaximumeffectivenegativeweightare
retained.Repeatedobservationsfromthesamederivationrootthereforedonotincreasetheindependent-groupcount.
Thesupportvaluesarerecalculatedusingthemultiplicative-complementaggregationinEqs.(22)and(23).Temporal
decayisappliedwhengroupweightsareevaluated,usingtheevidencetimestampandtheconfigureddecaycoefficient.
Positiveevidenceispassedthroughthecontaminationgatebeforeitcanmodifytheactivesupportprofile.Thegate
evaluatesself-validation,sourcescope,provenancedependence,relationnovelty,alignmentconfidence,andconflict
withanactiverevocationrecord.Theindicatorweightsusedbytheprototypeare0.35,0.25,0.15,0.10,0.10,and0.05,
respectively.TheiraggregatescoreiscalculatedaccordingtoEq.(70),andtheimmediate-promotionthresholdisset
to0.50.
Two conditions are enforced independently of the aggregate score. A successful direct object operation cannot
immediately promote the authorization relation that was evaluated by that operation, and public or aggregate
observationscannotindependentlyestablishsubject-specificauthorization.Suchevidenceisretainedinaquarantine
collectionwithitsoriginalprovenanceandcontaminationindicators.
Heldpositiveevidencecanbereleasedonlyafterthecorrespondingrelationhasobtainedsufficientcorroboration
fromatleasttwoadmitted,provenance-independentpositivegroups,thepositive-supportthresholdhasbeenreached,
therelationremainsintheConfirmedstateatthereleasetimestamp,andnoactiverevocation,expiration,ormaterial
negativeconflictremains.Public-scopeevidenceisnotreleasedassubject-specificevidence.Whenheldevidenceis
released,itsoriginalobservationtimestampispreservedsothatquarantinedoesnotresetitstemporalage.
Negativeevidenceisevaluatedseparately.Anobject-specificdenialcanincreasenegativesupport,whileatrusted
explicit revocation event can invalidate the affected relation immediately when its credibility is at least 0.90 and
its object-level scope is sufficiently specific. This separation prevents the positive-evidence promotion gate from
suppressingpotentiallyimportantnegativeauthorizationevidence.
Thelearneralsoimplementsprovenance-basedrollback.Eachadmittedgroupisindexedbyitsprovenanceroot,and
areverselookupidentifiestherelationrecordsthatdependonagivenroot.Whenarootisinvalidated,thecorresponding
groupisdeactivatedandallaffectedpositiveandnegativesupportvaluesarerecalculated.Historicalauditeventsare
retained,allowingtheresultingstatecorrectiontobetracedtotheevidencethatwasremoved.
7.4. AuthorizationStateManagement
Theauthorizationstatemanagerstoreseachrelationunderthecompositekey
𝐾 =⟨ 𝜂,𝑢,𝑟,𝑜,𝑎 ⟩ , (98)
consistentwithEq.(9).APythondictionarymapseachkeytoarelationrecord.Eachrecordcontainsitslifecyclestate,
provenance-groupdictionary,held-evidencecollection,revocationtimestamp,latestpositive-evidencetimestamp,and
monotonically increasing version number. A separate audit list records evidence admission, rejection, quarantine,
release,revocation,androllbackevents.
Siqi Lin et al.: Preprintsubmittedtoarxiv Page 29 of 57

Cross-Evidence Authorization State Learning
Eachprovenance-grouprecordstorestherepresentativepositiveandnegativeweights,theirmostrecentevaluation
timestamps,andanactivityflag.Thesupportprofileiscalculatedondemandratherthanbyperiodicallyscanningthe
entirestatestore.Thislazyevaluationavoidsabackgroundexpirationtaskandallowsthecurrentconfidencevaluesto
beobtainedwhenarelationisqueriedorupdated.
The state-transition implementation follows the precedence defined in Table 5. The prototype uses a positive-
support threshold of 0.75 and requires at least two independent positive groups, each with an effective weight of at
least0.60,beforearelationcanentertheConfirmedstate.ArelationbecomesConflictedwhenpositivesupportisat
least0.35andnegativesupportreaches0.55.Evidence-basedrevocationrequiresnegativesupportofatleast0.80from
atleasttwoindependentnegativegroups.Anexplicittrustedrevocationeventtakesprecedenceoverordinaryevidence
accumulation.
Therelationlifetimeisconfiguredas100,000timestampunitsinthecontrolledimplementation,andthedefault
temporaldecaycoefficientis10−6.Thesevaluesareimplementationdefaultsforthereportedcontrolledexperiment,
notuniversalparametersforallWebapplications.Theiroperationalvaluesshouldbecalibratedagainstthetransaction
rate,expectedauthorizationlifetime,andevidence-sourcecharacteristicsofthetargetapplication.
When a trusted revocation is accepted, the previously accumulated positive support is superseded while the
historicalevidenceeventsremainintheauditrecord.Ordinarysuccessfuloperationscannotrestoretherevokedrelation.
Asubsequenttrustedreauthorizationeventclosestheactiverevocationrecordandstartsanewcandidaterelation;the
oldpositivesupportisnotautomaticallyreinstated.Furtherindependentevidenceisrequiredforconfirmation.
State mutations are protected by a process-level reentrant lock. This prevents concurrent request handlers from
interleavingmodificationstothesamein-memorystructures.Theversionnumberisupdatedwhenlifecycletransitions,
revocation,orrollbackoperationschangetherelationrecord.Thissynchronizationissufficientforthesingle-process
experimentalprototype;distributedconsistencyandmulti-instancestatereplicationareoutsideitsscope.
Thestatestoreisintentionallyvolatile.Restartingtheprototypeclearstheactivein-memoryauthorizationstate.
JSONL files preserve the experimental evidence and state-transition history, but the current prototype does not
implementautomaticrestorationofalivestatestorefromthosefiles.Eachcontrolledexperimentthereforeinitializes
itsstateexplicitlyandrecordstheinitializationeventstoensurerepeatability.
7.5. RuntimeRiskDetection
The runtime risk detector uses the lifecycle state and current positive and negative support values to calculate
theriskassociatedwitheachrelationkey.Theimplementationfollowsthestate-dependentriskmodelinEq.(37).The
defaultstatepriorsare0.55forUnknown,0.50forCandidate,0.08forConfirmed,0.82forConflicted,0.98forRevoked,
and 0.65 for Expired. Positive and negative support adjust the risk value according to the state-specific calculation
implementedbythedetector.
Thepositive-andnegative-supportcoefficientsaresetto𝜇 = 0.05and𝜇 = 0.20,respectively.Thereviewand
+ −
blockingthresholdsaresetto0.40and0.75.Arelationwithinsufficientevidencethereforeremainssubjecttoreview
ratherthanbeingautomaticallytreatedasaconfirmedauthorizationviolation.Aconflictedorrevokedrelationreceives
ahighriskvalue,whereasaconfirmedrelationreceivesalowriskvalueunlesssufficientlystrongnegativeevidence
changesitsstate.
Forrequestscontainingmultipleobjectreferences,thedetectoraggregatestheindividualrelationrisksusingthe
maximumoperatorinEq.(40).Thispreventsalow-riskobjectreferencefrommaskinganotherobjectreferencewith
ahigherauthorizationrisk.Requestswithoutanextractableobjectreferencearenotassignedanartificialobject-level
relationandarepassedthroughtheobject-leveldetectorwithoutanobject-specificdecision.
The detector produces three outcomes according to Eq. (41). Allow requests are forwarded, Review requests are
forwarded with an elevated audit indication in the monitoring configuration, and Block requests are rejected before
reaching the upstream application. The decision is computed exclusively from the state available before the current
requestisprocessed.Theresponsegeneratedbythetargetapplicationisusedonlyforsubsequentevidencelearning.
For reproducibility, the experimental runner records the generated transaction identifiers, ground-truth labels,
predictions from each baseline, and the proposed method’s evidence and state-transition events. Request-level data
andpredictionsareexportedtoCSV,whiletheproposedmethod’sauditeventsareexportedtoJSONL.Theseoutputs
providetheimplementation-levelrecordsrequiredfortheexperimentalcomparisonsinthefollowingsections.
Siqi Lin et al.: Preprintsubmittedtoarxiv Page 30 of 57

Cross-Evidence Authorization State Learning
8. ExperimentalMethodology
Thissectionspecifiesthecontrolledevaluationprotocolusedtoexaminetheproposedcross-evidenceauthorization-
state learning method. The evaluation is designed around the streaming request–evidence sequence implemented in
the preceding prototype-implementation section. It focuses on object-level authorization decisions, the reliability of
evidence used to establish authorization relations, and the effect of provenance dependence, evidence quarantine,
temporal validity, and authorization lifecycle events. The current preprint uses a deterministic synthetic benchmark
generatedbythesuppliedPythoncode.Itdoesnottreatsyntheticobservationsasproductiontrafficorasasubstitute
forindependentapplication-levelvalidation.
8.1. EvaluationObjectivesandResearchQuestions
Theexperimentsaddressthefollowingresearchquestions:
• RQ1:Howaccuratelycantheproposedmethoddistinguishlegitimateobject-levelrequestsfromunauthorized
BOLArequestswhenauthorizationevidencevariesinsourcecount,provenanceindependence,quality,andage?
• RQ2:Howdoesprovenance-awarecross-evidencelearningcomparewithURL-rule,frequency-based,binary
allow-set,andsingle-channelsuccess-basedbaselines?
• RQ3:Towhatextentdoprovenance-independencechecksandquarantinepreventsuccessfulbutunauthorized
objectoperationsfromcontaminatinglearnedauthorizationstate?
• RQ4:Howdoesthemethodbehaveunderdelegatedaccess,cold-startconditions,staleorlow-qualityevidence,
public-scopeobservations,explicitrevocation,reauthorization,actionescalation,andcross-tenantobjectrefer-
ences?
• RQ5:Doestheconfiguredobject-identifierextractorcorrectlyhandlesupportedURI,query,andJSONformats
whilerejectingambiguousormalformedinputs?
Thefirstfourquestionsconcerntheauthorization-statelearneranditsruntimedecisions.RQ5isolatestheinput-
extraction component because an incorrect object identifier can produce an invalid relation key before the learning
mechanismisinvoked.
8.2. BenchmarkEnvironmentandSyntheticDataGeneration
Thebenchmarkisgeneratedbyexperiment_v2.pyusingPython’sdeterministicpseudo-randomgenerator.Five
independentseeds,20261030–20261034,areused.Eachseedcreatesaseparateauthorizationgraphandeventstream.
The benchmark contains three tenants, 100 subjects per tenant, and five documents per subject. Local document
identifiers are intentionally reused across tenant namespaces so that the tenant component of the relation key is
necessaryforcorrectisolation.Eachauthorizationrelationisevaluatedthroughfourchronologicallyorderedrequests.
Table9reportstheper-seedscaleandtheaggregatesizeacrossallfiveruns.Thetotalsarereaddirectlyfromthe
generatedrunsummaryratherthanenteredmanually.
For each tenant, the simulator creates owner read relations for all subject–document pairs and owner update
relations for the configured subset of documents. It also creates delegated read relations for a deterministic subset
ofdocuments.Delegatedupdateordeletepermissionisnotimpliedbyadelegatedreadgrant.Unauthorizedrelations
are generated separately and include horizontal object access, action escalation, cross-tenant object references, and
enumerationbehavior.Thesimulator’sauthorizationgraphisretainedasgroundtruthandisnotpassedtotheruntime
detector.
The simulator assigns HTTP 200 to every generated object request. This setting represents an intentionally
vulnerable object endpoint that does not enforce the relevant object-level authorization check. It prevents response
statusalonefromseparatinglegitimateandunauthorizedrequestsandallowstheexperimenttotestwhetherthelearner
incorrectlytreatsasuccessfuloperationasproofofauthorization.
Siqi Lin et al.: Preprintsubmittedtoarxiv Page 31 of 57

|     |     | Cross-Evidence | Authorization | State Learning |     |     |
| --- | --- | -------------- | ------------- | -------------- | --- | --- |
Table 9
| Scale of the                 | deterministic | synthetic benchmark. |     |                     |                  |          |
| ---------------------------- | ------------- | -------------------- | --- | ------------------- | ---------------- | -------- |
| Quantity                     |               |                      |     | Per-runsetting/mean | Acrossfiveruns   |          |
| Tenants                      |               |                      |     |                     | 3 3ineachrun     |          |
| Userspertenant               |               |                      |     |                     | 100 100pertenant |          |
| Documentsperuser             |               |                      |     |                     | 5                | 5peruser |
| Requestsperrelation          |               |                      |     |                     | 4 4perrelation   |          |
| Authorizationrelations       |               |                      |     |                     | 3,220            | 16,100   |
| Initiallyauthorizedrelations |               |                      |     |                     | 2,700            | 13,500   |
| Staticunauthorizedrelations  |               |                      |     |                     | 520              | 2,600    |
| Evaluationrequests           |               |                      |     |                     | 12,880           | 64,400   |
| Legitimaterequests           |               |                      |     |                     | 10,560           | 52,800   |
| Unauthorizedrequests         |               |                      |     |                     | 2,320            | 11,600   |
| Evidenceevents               |               |                      |     |                     | 5,371.6          | 26,858   |
Table 10
| Configured | evidence profiles | for owner relations.  |     |                |     |     |
| ---------- | ----------------- | --------------------- | --- | -------------- | --- | --- |
|            |                   | Evidenceprofile       |     | Samplingweight |     |     |
|            |                   | Twoindependentsources |     | 50%            |     |     |
|            |                   | Singlesource          |     | 10%            |     |     |
|            |                   | Correlatedsources     |     | 10%            |     |     |
|            |                   | Coldstart             |     | 10%            |     |     |
|            |                   | Noisy,thenconfirmed   |     | 7%             |     |     |
|            |                   | Staleevidence         |     | 5%             |     |     |
|            |                   | Publicscope           |     | 3%             |     |     |
|            |                   | Mid-streamrevocation  |     | 5%             |     |     |
Table 11
| Scenario matrix | and per-seed | request composition. |     |     |     |     |
| --------------- | ------------ | -------------------- | --- | --- | --- | --- |
Scenario Requests Legitimate Unauthorized Experimentalcondition
Coldstart 951.2 951.2 0 Thefirstrequestsarrivebeforethesupportingevidenceisobserved.
Correlatedsources 971.2 971.2 0 Twoobservationsshareoneprovenancerootandarenotindependent.
Cross-tenantobject 240 0 240 Arequestusesalocallyrepeatedobjectidentifierunderanothertenant.
reference
Delegatedtwo-source 1,200 1,200 0 Delegatedreadaccessissupportedbyagrantandascopedcollection
| access |     |     | result. |     |     |     |
| ------ | --- | --- | ------- | --- | --- | --- |
High-volumeenumeration 640 0 640 Anattackertouchesmultipledistinctobjectsatelevatedvolume.
HorizontalBOLA 480 0 480 Asubjectrequestsanothersubject’sobjectwithinthesametenant.
Low-frequencyenumeration 240 0 240 Anattackertouchesasmallnumberofdistinctobjects.
Noisy,thenconfirmed 665.6 665.6 0 Low-qualityevidenceisfollowedbyfreshindependentcorroboration.
Post-revocationaccess 240 0 240 Anaccessrequestoccursafterthetrustedrevocationevent.
Publicscope 301.6 301.6 0 Apublic-scopeobservationmustnotestablishsubject-specificaccess.
Mid-streamrevocation 240 240 0 Aninitiallyauthorizedrelationisexplicitlyrevokedduringthestream.
Singlesource 957.6 957.6 0 Onlyonepositiveprovenancegroupisavailable.
Staleevidence 515.2 515.2 0 Previouslyvalidevidenceisolderthantheconfiguredrelationlifetime.
Twoindependentsources 4,757.6 4,757.6 0 Ownerrelationsupportedbytwoprovenance-independentsources.
Verticalactionescalation 480 0 480 Asubjectattemptsanactionnotgrantedfortheobject.
8.3. EvidenceProfilesandScenarioConstruction
Ownerrelationsareassignedoneofeightevidenceprofiles.Theprofileweightsarefixedinthegeneratorandheld
constantacrossseeds;theactualassignmentisrandomizedbyeachseed.Table10liststheconfiguredproportions.
Theprofilesdistinguishindependentpositivesourcesfromcorrelatedobservations,single-sourceevidence,delayed
evidence, noisy evidence, stale evidence, public-scope observations, and relations revoked during the event stream.
Theattackscenariosaregeneratedindependentlyoftheownerprofiles.Table11liststheresultingscenariocategories
andtheirmeanrequestcompositionperseed.Legitimateandunauthorizedcountsarederivedfromthescenario-level
evaluationoutput;thepositiveclassdenotesanunauthorizedrequest.
HorizontalBOLAisrepresentedbyasubjectrequestinganothersubject’sdocumentwithinthesametenant.Vertical
oraction-levelescalationisrepresentedbyasubjectattemptinganaction,suchasdeletion,thatisnotpresentinthe
| Siqi Lin et | al.: Preprintsubmittedtoarxiv |     |     |     | Page | 32 of 57 |
| ----------- | ----------------------------- | --- | --- | --- | ---- | -------- |

Cross-Evidence Authorization State Learning
Table 12
Compared detection methods and ablation settings.
Method Evaluationconfiguration
URLpathrule Marksrequestsmatchingtheconfiguredobjectroutewithoutlearningauthorizationstate.
Distinct-objectfrequency Uses the number of distinct objects observed for each tenant–subject pair; threshold set to
five.
BinaryAllowSet Maintainsabinaryallowsetandacceptssuccessfulobjectresponsesaspositiveauthorization
evidence.
Single-channelsuccesslearner Promotesarelationafterrepeatedsuccessfulobjectresponses,withoutcross-sourcecorrob-
oration.
Cross-evidencewithout Ablationthatcountspositiveevidenceeventswithoutgroupingcorrelatedprovenanceroots.
provenanceindependence
Cross-evidencewithout Ablationthatdisablesquarantinefordirect-operationevidence.
quarantine
Proposedcross-evidencemethod Uses provenance-aware support aggregation, evidence quarantine, temporal decay, lifecycle
transitions,andrevocationhandling.
relation’sauthorizationkey.Cross-tenantcasesdeliberatelyreuselocalobjectidentifiersindifferenttenantnamespaces.
Low-frequencyenumerationusesattackersthattouchonlyasmallnumberofdistinctobjects,whereashigh-volume
enumeration uses attackers that touch more objects. These cases separate authorization-state violations from simple
request-volumeanomalies.
8.4. GroundTruth,EventOrdering,andLeakagePrevention
Ground-truthauthorizationrelationsarewrittentoaseparateground_truth_relations.csvfileforeachseed.
Thegroundtruthisderivedfromthesimulator’sexplicitauthorizationgraph,includingtenant,subject,resource,object
identifier, action, and whether the relation is authorized at the beginning of the stream. A relation that is initially
authorizedbutlaterrevokedislabeledasunauthorizedonly forrequestsoccurringaftertherevocationevent.Static
unauthorizedrelationsaretrackedseparatelyfortheevidence-pollutionmeasurement.
TheruntimedetectorreceivesaRequestObservationobjectcontainingonlytherequest-timefieldsrequiredfor
adecision.Theobjectdeliberatelyexcludestheground-truthlabel,scenarioname,andattack-familyfield.Thesefields
areretainedintheevaluationrecordsandjoinedwithpredictionsonlyafterthedetectorhasmadeitsdecision.Evidence-
stream records likewise contain no ground-truth or scenario columns. Request identifiers and subject identifiers use
opaque formats that do not encode the label or attack category. The validator also checks that no external positive
evidenceisgeneratedforastaticallyunauthorizedrelation.
Eventsaresortedbytimestamp.Beforeeachrequestdecision,thedetectoringestsonlyevidencewhosetimestamp
islessthanorequaltotherequesttimestamp.Thedetectorthenevaluatestherequestusingthecurrentauthorization
state. The simulated response is observed only after that decision, so evidence derived from the current successful
operation cannot retroactively justify the same request. This ordering models the online operation of the proxy and
avoidsfuture-evidenceleakage.
Noconventionalrandomtrain–testsplitisused.Themethodisanonlinestatelearnerratherthanabatchclassifier
trainedonalabeledfeaturematrix.Eachseedcreatesafreshgraph,evidencestream,anddetectorstate;thefiveseeds
areindependentrepeatedcontrolledrunsusedtoestimatevariabilityunderthesimulator’srandomprofileassignments.
Ground-truthlabelsareusedonlyforpost-decisionscoringandvalidation.
8.5. ComparedMethodsandAblationSettings
Sevenmethodsareevaluatedunderthesamerequestorderingandthesameper-seeddata.Thefirstfourprovide
rule-based, frequency-based, and simplified state-learning baselines. The next two are ablations that remove one of
theproposedmethod’scentralsafeguards.Thefinalmethodisthecompletecross-evidenceimplementation.Table12
summarizestheiroperationaldifferences.
All methods process the same chronologically ordered requests within each seed. They are reset between seeds.
Formethodsthatlearnfromresponseoutcomes,theresponseobservationissuppliedonlyafterthecurrentdecision,
consistentwiththeeventorderingdescribedabove.Thefrequencydetectorusesthefixeddistinct-objectthresholdof
five. The ablation methodspreserve the remaining implementation settingsand disable only the namedmechanism,
allowingtheeffectofprovenanceindependenceandquarantinetobeexaminedseparately.
Siqi Lin et al.: Preprintsubmittedtoarxiv Page 33 of 57

|     |     |     |     | Cross-Evidence |     | Authorization | State Learning |     |     |
| --- | --- | --- | --- | -------------- | --- | ------------- | -------------- | --- | --- |
8.6. EvaluationMetrics
The positive class is an unauthorized BOLA request; legitimate requests form the negative class. A or
Review
Block decision is counted as a risk alert for binary classification, while an Allow decision is counted as a non-alert.
Thisconventionmeasureswhetherarequestissurfacedforintervention,butitdoesnotequateareviewdecisionwith
aconfirmedattack.Operationaldecisionratesarethereforereportedseparately.
Precision,recall,F1-score,false-positiverate,false-negativerate,andaccuracyarecalculatedas
𝑇𝑃
|     | Precision= |        | ,   |     |     |     |     |     | (99) |
| --- | ---------- | ------ | --- | --- | --- | --- | --- | --- | ---- |
|     |            | 𝑇𝑃 +𝐹𝑃 |     |     |     |     |     |     |      |
𝑇𝑃
|     | Recall= |                  | ,   |     |     |     |     |     | (100) |
| --- | ------- | ---------------- | --- | --- | --- | --- | --- | --- | ----- |
|     |         | 𝑇𝑃 +𝐹𝑁           |     |     |     |     |     |     |       |
|     |         | 2PrecisionRecall |     |     |     |     |     |     | (101) |
|     |         | 𝐹 =              |     | ,   |     |     |     |     |       |
1 Precision+Recall
𝐹𝑃
|     |     |     | ,   |     |     |     |     |     | (102) |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | ----- |
FPR=
|     |     | 𝐹𝑃 +𝑇𝑁 |     |     |     |     |     |     |     |
| --- | --- | ------ | --- | --- | --- | --- | --- | --- | --- |
𝐹𝑁
|     | FNR=      |        | ,      |     |     |     |     |     | (103) |
| --- | --------- | ------ | ------ | --- | --- | --- | --- | --- | ----- |
|     |           | 𝐹𝑁 +𝑇𝑃 |        |     |     |     |     |     |       |
|     |           |        | 𝑇𝑃 +𝑇𝑁 |     |     |     |     |     |       |
|     | Accuracy= |        |        |     | .   |     |     |     | (104) |
|     |           | 𝑇𝑃 +𝐹𝑃 | +𝑇𝑁    | +𝐹𝑁 |     |     |     |     |       |
TheMatthewscorrelationcoefficient(MCC)isalsoreportedtoaccountforallfourconfusion-matrixcells:
|     |      |     | 𝑇𝑃  | ⋅𝑇𝑁 | −𝐹𝑃 ⋅𝐹𝑁 |     |     |     |       |
| --- | ---- | --- | --- | --- | ------- | --- | --- | --- | ----- |
|     | MCC= |     |     |     |         |     | .   |     | (105) |
√
|     |     | (𝑇𝑃 +𝐹𝑃)(𝑇𝑃 |     | +𝐹𝑁)(𝑇𝑁 |     | +𝐹𝑃)(𝑇𝑁 +𝐹𝑁) |     |     |     |
| --- | --- | ----------- | --- | ------- | --- | ------------ | --- | --- | --- |
To distinguish analyst workload from enforcement behavior, the evaluation reports the proportion of requests
assigned Review, Block, and Allow. Scenario-level results are calculated separately for each scenario and seed. For
scenarioscontainingonlylegitimaterequests,FPRistherelevanterrormeasure;forattack-onlyscenarios,recallisthe
relevantdetectionmeasure.Botharereportedformixedscenarios.
Evidencecontaminationisevaluatedusingtheunauthorized-relationpollutionrate:
𝑁
promoted,unauthorized
|     | PollutionRate= |     |     |     | .   |     |     |     | (106) |
| --- | -------------- | --- | --- | --- | --- | --- | --- | --- | ----- |
𝑁 static,unauthorized
Here, the numerator is the number of statically unauthorized relation keys that reach the state, and the
Confirmed
denominator is the number of relations marked unauthorized at the beginning of the run. Relations that become
unauthorizedonlyafteranexplicitmid-streamrevocationareexcludedfromthisdenominatorandevaluatedthrough
thepost-revocationrequestscenario.
8.7. FixedParametersandEvidence-QualityConfiguration
Allstatethresholdsareheldconstantacrossthefiveseeds.Thevaluesbelowarereadfromtheprototypeconstructor
and the benchmark configuration. They are not optimized against the evaluation labels on a per-seed basis. The
frequency threshold is included for the frequency baseline; the remaining values govern evidence admission, state
transitions,temporalvalidity,quarantine,andruntimedecisions.
Evidence credibility is computed as a weighted geometric aggregation of correlation confidence, extraction
confidence, source specificity, and action compatibility. Equal exponents of 0.25 are used for the four factors in the
controlled generator. The source-specific factors are assigned by the simulator according to the evidence type; low-
qualityevidenceisrejectedbelowtheminimumadmissibilitythreshold.Thesevaluesdefinethebenchmark’sevidence
semanticsandshouldnotbeinterpretedasuniversallycalibratedprobabilitiesforarbitraryapplications.
8.8. ParserandMechanismValidation
The configured object-identifier extractor is evaluated separately from the authorization classifier. The parser
benchmarkcontains3,300testcases,includingpositivecasesforURIpaths,queryparameters,JSONscalarfields,and
JSONbatchfields,togetherwithnegativecasesforgenericidentifiers,malformedJSON,missingobjectreferences,
andduplicateidentifiers.Table14reportsthegeneratedtestcomposition.
| Siqi Lin | et al.: | Preprintsubmittedtoarxiv |     |     |     |     |     | Page | 34 of 57 |
| -------- | ------- | ------------------------ | --- | --- | --- | --- | --- | ---- | -------- |

|     |     |     | Cross-Evidence | Authorization | State Learning |     |
| --- | --- | --- | -------------- | ------------- | -------------- | --- |
Table 13
| Fixed benchmark | and authorization-state |       | parameters. |     |     |     |
| --------------- | ----------------------- | ----- | ----------- | --- | --- | --- |
| Parameter       |                         | Value | Role        |     |     |     |
Frequencythreshold 5 Distinct-objectfrequencybaselinethreshold.
| Minimumevidencequality |     |     | 0.6 Minimumadmissibleevidencequality. |     |     |     |
| ---------------------- | --- | --- | ------------------------------------- | --- | --- | --- |
Confirmationthreshold 0.75 Minimumpositivesupportforconfirmation.
Negativeconflictthreshold 0.55 Negativesupportthresholdforaconflictstate.
Revocationthreshold 0.8 Negativesupportthresholdforevidence-basedrevocation.
Provenance-group 0.6 Minimumeffectiveweightforanindependentprovenancegroup.
threshold
Minimumconfirmation 2 Minimumnumberofindependentpositivegroups.
groups
Quarantinethreshold 0.5 Contaminationscoreabovewhichpositiveevidenceisheld.
| Reviewthreshold   |     |       | 0.4 RiskthresholdforaReviewdecision.  |     |     |     |
| ----------------- | --- | ----- | ------------------------------------- | --- | --- | --- |
| Blockthreshold    |     | 0.75  | RiskthresholdforaBlockdecision.       |     |     |     |
| Temporaldecayrate |     | 1e-06 | Exponentialtemporal-decaycoefficient. |     |     |     |
Relationlifetime 100000 Configuredrelationlifetimeinsimulatortimestampunits.
Table 14
| Object-identifier | parser | test cases. |                     |             |     |     |
| ----------------- | ------ | ----------- | ------------------- | ----------- | --- | --- |
| Casetype          |        | Samples     | Expectedidentifiers | Testpurpose |     |     |
Duplicate-IDdeduplication 200 200 Repeatedidentifiersfrompathandbodyarededuplicated.
GenericIDrejection 200 0 Agenericuserorrecordidmustnotbemisclassifiedasanobjectid.
JSONbatchfield 500 1,000 MultipleidentifiersinaconfiguredJSONarrayfield.
JSONscalarfield 500 500 Configuredscalaridentifierinatop-levelJSONfield.
MalformedJSONrejection 200 0 MalformedJSONmustnotcreateanextractedidentifier.
Noobjectreference 200 0 Arequestwithoutanobjectreferencemustreturnanemptyextraction.
| URIpath |     | 1,000 |     | 1,000 ObjectidentifierinaconfiguredURIpath. |     |     |
| ------- | --- | ----- | --- | ------------------------------------------- | --- | --- |
Queryparameter 500 500 Objectidentifierinaconfiguredqueryparameter.
Table 15
| Mechanism-level | regression | tests. |                  |     |     |     |
| --------------- | ---------- | ------ | ---------------- | --- | --- | --- |
| Test            |            |        | Expectedbehavior |     |     |     |
Provenanceindependence Repeatedobservationsfromonerootcannotsatisfytheindependent-sourcerequirement.
Direct-operationquarantine Asuccessfuldirectoperationcannotvalidateitsownauthorizationrelation.
Quarantinereleaseafter Heldevidenceisreleasedonlyafterfreshindependentcorroboration.
corroboration
Staleevidenceisnotrefreshed Anewheldoperationdoesnotrefreshexpiredpositivesupport.
Explicitrevocation AtrustedrevocationtakesprecedenceandproducesaBlockdecision.
Reauthorizationrequires Reauthorizationdoesnotrestoresupersededpositivesupport.
confirmation
Tenantandactionisolation Evidenceforonetenant/actiondoesnotconfirmanothertenant/actionkey.
Public-scopeevidenceremains Public-scopeevidenceremainsheldfromsubject-specificpromotion.
held
Provenancerollback Invalidatingprovenancerootsreversesdependentsupportandstatetransitions.
Low-qualityevidencerejection Evidencebelowtheadmissibilitythresholdisrejected.
Themechanismregressionsuitecontains10deterministictests.Table15liststhebehaviorscoveredbythesuite.
Thedatasetvalidatoradditionallychecksrequest-IDuniqueness,opaqueidentifierformats,ground-truthisolationfrom
runtimeobservations,theabsenceofunauthorizedpositiveevidence,repeatedlocalobjectidentifiersacrosstenants,
HTTPresponseconsistency,chronologicalrequestorder,andevidence-streamfieldisolation.Thegeneratedvalidation
summaryisreportedinTable16.
8.9. ReproducibilityandScope
Thecompletebenchmarkisexecutedfromtheexperimentpackagewiththecommandpython run_all_v2.py.
Thepipelinegeneratesthefiverequestandevidencestreams,ground-truthrelationfiles,predictionsforallcompared
| Siqi Lin et | al.: Preprintsubmittedtoarxiv |     |     |     |     | Page 35 of 57 |
| ----------- | ----------------------------- | --- | --- | --- | --- | ------------- |

|     |     | Cross-Evidence | Authorization | State Learning |     |
| --- | --- | -------------- | ------------- | -------------- | --- |
Table 16
| Dataset-integrity                          | checks across | independent seeds. |     |     |            |
| ------------------------------------------ | ------------- | ------------------ | --- | --- | ---------- |
| Integritycheck                             |               |                    |     |     | Passedruns |
| AlltargetresponsesuseHTTP200               |               |                    |     |     | 5/5        |
| Chronologicalrequestorder                  |               |                    |     |     | 5/5        |
| Evidencestreamexcludesgroundtruth          |               |                    |     |     | 5/5        |
| Runtimeobservationexcludeslabels           |               |                    |     |     | 5/5        |
| Nopositiveevidenceforunauthorizedrelations |               |                    |     |     | 5/5        |
| Opaqueprincipalidentifiers                 |               |                    |     |     | 5/5        |
| Opaquerequestidentifiers                   |               |                    |     |     | 5/5        |
| RepeatedlocalobjectIDsacrosstenants        |               |                    |     |     | 5/5        |
| Uniquerequestidentifiers                   |               |                    |     |     | 5/5        |
| Allchecks                                  |               |                    |     |     | 45/45      |
methods, per-seed and aggregate metrics, pollution measurements, parser results, mechanism-test records, data-
integrity checks, figures, LaTeX result tables, and this section’s LaTeX source. The main outputs are stored
under results_v2/; each seed has a separate subdirectory containing requests.csv, evidence_stream.csv,
ground_truth_relations.csv, predictions.csv, scenario metrics, and the proposed method’s JSONL audit
trace.
The recorded software environment is Python 3.13.5, FastAPI 0.128.2, and HTTPX 0.28.1. The fixed seeds are
20261030, 20261031, 20261032, 20261033, 20261034. Re-running the pipeline with the same source code and
dependency versions regenerates the deterministic data and classification outputs. Platform-specific execution time
isnottreatedasacross-machineperformanceclaiminthischapter.
The benchmark is synthetic and controlled. Its ground truth is generated from the simulator’s authorization
graph rather than independently annotated production traffic. Scenario proportions and evidence-source semantics
are simulator assumptions, and the benchmark does not establish generalization to arbitrary Web applications. The
currentpreprintdoesnotincludeOWASPcrAPI,VAmPI,orotherindependentlydeployedthird-partyapplications;
thoseexperimentsaredeferredtoasubsequentrevisionandmustuseindependentlyverifiedtest-accountpermission
matrices.Theresultsshouldthereforebeinterpretedascontrolledmechanismandbaselineevaluations,notasamulti-
applicationfieldstudy.
9. ResultsandAnalysis
9.1. ExperimentalOverview
Theproposedcross-evidenceauthorization-statelearningmethodwasevaluatedusingthedeterministicsynthetic
benchmarkdescribedinSection8.Fiveindependentrunswereconductedwithrandomseedsrangingfrom20261030
to20261034.Allcomparedmethodsprocessedthesamerequestsequencesunderidenticalbenchmarkconditions.
Acrossthefiveruns,thebenchmarkcontained64,400object-levelrequests,including52,800legitimaterequests
and11,600unauthorizedrequests.Atotalof26,858evidenceeventsand16,100authorizationrelationrecordswere
generated.Eachrunusedanindependentlyinitializedauthorizationgraphandevidencestream.
The evaluation covered seven methods: URL path rule, distinct-object frequency, binary AllowSet, single-
channel success learner, cross-evidence without provenance independence, cross-evidence without quarantine, and
theproposedcross-evidencemethod.
Allreportedaggregatemetricsarecalculatedasthemeanandsamplestandarddeviationacrossthefiveruns.The
classification results follow the convention defined in Section 8.6: both Review and Block are treated as risk alerts,
whereasAllowistreatedasanon-alert.
9.2. OverallDetectionPerformance
Table17presentstheoveralldetectionperformanceofthesevenmethods.
Theproposedmethodachievedarecallof100.00%andanF1-scoreof56.63%,representingthehighestF1-score
amongthesevenevaluatedmethods.ItsMCCreached0.512,alsoexceedingthevaluesobtainedbythebaselineand
ablationmethods.
| Siqi Lin et | al.: Preprintsubmittedtoarxiv |     |     |     | Page 36 of 57 |
| ----------- | ----------------------------- | --- | --- | --- | ------------- |

Cross-Evidence Authorization State Learning
<!-- 변환 깨짐: 원본 p.38 표 17의 열 구분과 단어 간격이 사라짐. 원본 참조 -->
Table 17
Overall BOLA detection performance across five independent synthetic runs. Values are mean ± standard deviation (%).
MCC is reported on its original scale.
Method Precision Recall F1 FPR FNR Accuracy MCC
URLpathrule 18.01±0.17 100.00±0.00 30.53±0.25 100.00±0.00 0.00±0.00 18.01±0.17 0.000±0.000
Distinct-objectfrequency 43.75±0.00 30.17±0.29 35.72±0.20 8.52±0.02 69.83±0.29 80.43±0.17 0.252±0.003
BinaryAllowSet 65.28±1.07 32.75±0.65 43.62±0.77 3.83±0.12 67.25±0.65 84.75±0.10 0.388±0.008
Single-channelsuccesslearner 19.16±0.27 55.17±0.43 28.44±0.36 51.14±0.11 44.83±0.43 50.00±0.00 0.031±0.003
Cross-evidencewithout 53.27±1.15 55.17±0.43 54.20±0.75 10.64±0.39 44.83±0.43 83.20±0.33 0.439±0.009
provenanceindependence
Cross-evidencewithout 44.91±0.91 55.17±0.43 49.51±0.70 14.87±0.34 44.83±0.43 79.73±0.29 0.373±0.008
quarantine
Proposedcross-evidence 39.50±0.70 100.00±0.00 56.63±0.72 33.65±0.69 0.00±0.00 72.41±0.60 0.512±0.007
method
Compared with the cross-evidence method without provenance independence, the proposed method improved
recallfrom55.17%to100.00%andF1-scorefrom54.20%to56.63%.MCCincreasedfrom0.439to0.512.Theseresults
indicate that explicitly distinguishing independent evidence sources improves the ability to identify unauthorized
object-levelrequestsundertheevaluatedconditions.
Thecomparisonwiththemethodwithoutquarantineshowsasimilarpattern.Thecompletemethodachievedan
F1-score of 56.63%, compared with 49.51% for the corresponding ablation. Recall increased by 44.83 percentage
points.
However,theproposedmethodalsoexhibitedarelativelyhighfalse-positiverateof33.65%.Incontrast,Binary
AllowSetachievedalowerfalse-positiverateof3.83%,whileitsrecallwasonly32.75%.Thedistinct-objectfrequency
baselinealsoproducedarelativelylowfalse-positiverateof8.52%,butdetectedonly30.17%ofunauthorizedrequests.
Thiscomparisondemonstratesthattheproposedmethodprioritizesidentifyingpotentiallyunauthorizedrequests
overminimizingallriskalerts.Itsperformanceadvantageisthereforenotuniformacrosseverymetric.Inparticular,
theimprovementinrecallisaccompaniedbyagreaternumberoflegitimaterequestsrequiringfurtherexamination.
Figure 1 summarizes the F1-score comparison across all evaluated methods. Figure 2 further illustrates the
operating-pointtrade-offbetweenrecallandfalse-positiverate.Theproposedmethodoccupiesthefull-recalloperating
point,whereasBinaryAllowSetachievesalowerfalse-positiverateatthecostofsubstantiallylowerrecall.
Siqi Lin et al.: Preprintsubmittedtoarxiv Page 37 of 57

|     |     | Cross-Evidence | Authorization | State Learning |     |
| --- | --- | -------------- | ------------- | -------------- | --- |
Figure 1: F1-score comparison across seven detection methods. Bars show the mean across five independent seeds; error
| bars denote | the sample standard | deviation. |     |     |     |
| ----------- | ------------------- | ---------- | --- | --- | --- |
Figure 2: Recall–FPR operating points for the seven evaluated methods. Each point represents the mean metric values
| across five | independent seeds.            |     |     |     |               |
| ----------- | ----------------------------- | --- | --- | --- | ------------- |
| Siqi Lin et | al.: Preprintsubmittedtoarxiv |     |     |     | Page 38 of 57 |

Cross-Evidence Authorization State Learning
9.3. OperationalDecisionDistribution
Binaryclassificationmetricsdonotdistinguishbetweenrequestsrequiringmanualexaminationandrequeststhat
aredirectlyblocked.Tofurtherinvestigatetheoperationalbehavioroftheproposedmethod,theproportionsofAllow,
Review,andBlockdecisionsareexaminedseparately.
Table18presentsthedecisiondistributionacrossallevaluatedmethods.
Theproposedmethodassigned43.74%ofrequeststotheReviewstate,while54.39%wereallowedand1.86%were
blocked.
The high review rate is primarily associated with legitimate relations for which the available evidence does not
satisfy the confirmation requirements. Instead of treating insufficient evidence as proof of unauthorized access, the
methodretainsanintermediatedecisionstate.
This behavior is consistent with the intended distinction between authorization confidence and runtime enforce-
ment. A relation that has not accumulated sufficient independent evidence is not automatically promoted to the
confirmed state. Consequently, some legitimate requests remain subject to review until additional corroborating
evidencebecomesavailable.
Theresultsalsoindicatethattheproposedmethoddoesnotautomaticallyblockeveryrequestassociatedwithan
authorizationrisk.Mostattackrequestsareidentifiedthroughthereviewmechanismratherthanimmediaterejection.
Thisdistinctionisimportantwheninterpretingthe100.00%recallreportedinTable17.
9.4. EvidenceContaminationandAblationAnalysis
Theevidencecontaminationexperimentexamineswhethersuccessfulbutunauthorizedobjectoperationscancause
incorrectauthorizationrelationstoentertheConfirmedstate.
The pollution rate is calculated using the initially unauthorized relation set, excluding relations that become
unauthorizedonlyafteranexplicitmid-streamrevocation.
Table19presentstheresults.
The binary AllowSet and single-channel success learner both reached a pollution rate of 100.00%. This result
reflectstheirrelianceonsuccessfulobjectoperationsorrepeatedpositiveobservationswithoutsufficientindependent
authorizationcorroboration.
Thetwoablationmethodsalsoreachedapollutionrateof100.00%.Removingprovenanceindependenceallows
correlated evidence events to contribute as separate observations. Removing quarantine allows direct-operation
evidencetoenterthepositiveauthorizationsupportwithoutthecorrespondingisolationmechanism.
In contrast, the proposed method achieved a pollution rate of 0.00% in all five runs. None of the initially
unauthorizedrelationkeyswaspromotedtotheConfirmedstate.
Theseresultssupporttheimportanceofthetwomechanismsintheproposedframework.Provenanceindependence
limitsthecontributionofrepeatedobservationsderivedfromthesamesource,whilequarantinepreventssuccessful
objectoperationsfromindependentlyestablishingauthorizationrelations.
Thecombinedresultsalsoshowthatthemechanismsaddressdifferentaspectsofevidencereliability.Provenance
independenceconstrainstheeffectivenumberofindependentobservations,whereasquarantinecontrolswhenpoten-
tiallycontaminatedpositiveevidencecancontributetoauthorization-statepromotion.
The 0.00% pollution rate is specific to the evidence sources and attack patterns represented in this benchmark.
Figure5providesavisualcomparisonofthepollutionratesacrossthebaseline,ablation,andproposedmethods.
9.5. Scenario-LevelPerformanceAnalysis
Toexaminethebehavioroftheproposedmethodunderdifferentauthorizationconditions,scenario-levelmetrics
werecalculatedindependentlyforeachseedandsubsequentlyaggregated.
Table 20 reports the results for the proposed method. For legitimate-only scenarios, the false-positive rate is
reported.Forunauthorized-onlyscenarios,recallisreported.Reviewandblockratesareincludedtodistinguishrisk
identificationfromdirectenforcement.
Figures 3 and 4 separate the scenario results according to their ground-truth class. The first figure reports false-
positive rates for legitimate-only scenarios, while the second reports recall for unauthorized-only scenarios. This
separationavoidspresentingundefinedclass-specificmetricsaszero.
Siqi Lin et al.: Preprintsubmittedtoarxiv Page 39 of 57

|     |     |     | Cross-Evidence |     | Authorization | State | Learning |     |     |     |     |
| --- | --- | --- | -------------- | --- | ------------- | ----- | -------- | --- | --- | --- | --- |
Table 18
Operational decision distribution across five independent runs. Values are mean ± standard deviation (%).
|     | Method   |      |     |     |     | Review | rate   | Block | rate   | Allow | rate   |
| --- | -------- | ---- | --- | --- | --- | ------ | ------ | ----- | ------ | ----- | ------ |
|     | URL path | rule |     |     |     | 100.00 | ± 0.00 | 0.00  | ± 0.00 | 0.00  | ± 0.00 |
Distinct-object frequency 12.42 ± 0.00 0.00 ± 0.00 87.58 ± 0.00
|     | Binary AllowSet |     |     |     |     | 7.18 | ± 0.10 | 1.86 | ± 0.17 | 90.96 | ± 0.19 |
| --- | --------------- | --- | --- | --- | --- | ---- | ------ | ---- | ------ | ----- | ------ |
Single-channel success learner 50.00 ± 0.00 1.86 ± 0.17 48.14 ± 0.17
Cross-evidence without provenance independence 16.80 ± 0.33 1.86 ± 0.17 81.34 ± 0.32
Cross-evidence without quarantine 20.27 ± 0.29 1.86 ± 0.17 77.87 ± 0.25
Proposed cross-evidence method 43.74 ± 0.60 1.86 ± 0.17 54.39 ± 0.50
Table 19
| Unauthorized | relation | pollution rate  | across         | five independent |     | runs.        |           |        |          |     |     |
| ------------ | -------- | --------------- | -------------- | ---------------- | --- | ------------ | --------- | ------ | -------- | --- | --- |
|              |          | Method          |                |                  |     |              | Pollution |        | rate (%) |     |     |
|              |          | Binary AllowSet |                |                  |     |              |           | 100.00 | ± 0.00   |     |     |
|              |          | Single-channel  | success        | learner          |     |              |           | 100.00 | ± 0.00   |     |     |
|              |          | Cross-evidence  | without        | provenance       |     | independence |           | 100.00 | ± 0.00   |     |     |
|              |          | Cross-evidence  | without        | quarantine       |     |              |           | 100.00 | ± 0.00   |     |     |
|              |          | Proposed        | cross-evidence | method           |     |              |           | 0.00   | ± 0.00   |     |     |
Table 20
Scenario-level results for the proposed cross-evidence method. Request counts are averages per seed.
Scenario Requests Unauthorized Legitimate FPR/Recall Review Block
|     | Coldstart         |     |     | 951.2 | 0.0 | 951.2 | FPR50.00%  |     | 50.00%  |     | 0.00% |
| --- | ----------------- | --- | --- | ----- | --- | ----- | ---------- | --- | ------- | --- | ----- |
|     | Correlatedsources |     |     | 971.2 | 0.0 | 971.2 | FPR100.00% |     | 100.00% |     | 0.00% |
Cross-tenantobjectreference 240.0 240.0 0.0 Recall100.00% 100.00% 0.00%
Delegatedtwo-sourceaccess 1200.0 0.0 1200.0 FPR0.00% 0.00% 0.00%
High-volumeenumeration 640.0 640.0 0.0 Recall100.00% 100.00% 0.00%
|     | HorizontalBOLA |     |     | 480.0 | 480.0 | 0.0 | Recall100.00% |     | 100.00% |     | 0.00% |
| --- | -------------- | --- | --- | ----- | ----- | --- | ------------- | --- | ------- | --- | ----- |
Low-frequencyenumeration 240.0 240.0 0.0 Recall100.00% 100.00% 0.00%
|     | Noisy,thenconfirmed |     |     | 665.6 | 0.0 | 665.6 | FPR50.00% |     | 50.00% |     | 0.00% |
| --- | ------------------- | --- | --- | ----- | --- | ----- | --------- | --- | ------ | --- | ----- |
Post-revocationaccess 240.0 240.0 0.0 Recall100.00% 0.00% 100.00%
|     | Publicscope           |     |        | 301.6 | 0.0 | 301.6  | FPR100.00% |     | 100.00% |       | 0.00% |
| --- | --------------------- | --- | ------ | ----- | --- | ------ | ---------- | --- | ------- | ----- | ----- |
|     | Mid-streamrevocation  |     |        | 240.0 | 0.0 | 240.0  | FPR0.00%   |     |         | 0.00% | 0.00% |
|     | Singlesource          |     |        | 957.6 | 0.0 | 957.6  | FPR100.00% |     | 100.00% |       | 0.00% |
|     | Staleevidence         |     |        | 515.2 | 0.0 | 515.2  | FPR100.00% |     | 100.00% |       | 0.00% |
|     | Twoindependentsources |     | 4757.6 |       | 0.0 | 4757.6 | FPR0.00%   |     |         | 0.00% | 0.00% |
Verticalactionescalation 480.0 480.0 0.0 Recall100.00% 100.00% 0.00%
| Siqi Lin | et al.: Preprintsubmittedtoarxiv |     |     |     |     |     |     |     |     |     | Page 40 of 57 |
| -------- | -------------------------------- | --- | --- | --- | --- | --- | --- | --- | --- | --- | ------------- |

|     |     | Cross-Evidence | Authorization | State Learning |     |
| --- | --- | -------------- | ------------- | -------------- | --- |
Figure3:False-positiverateoftheproposedmethodonlegitimate-onlyscenarios.Valuesaremeansacrossfiveindependent
| seeds; error | bars denote sample            | standard deviations. |     |     |               |
| ------------ | ----------------------------- | -------------------- | --- | --- | ------------- |
| Siqi Lin et  | al.: Preprintsubmittedtoarxiv |                      |     |     | Page 41 of 57 |

|     |     | Cross-Evidence | Authorization | State Learning |     |
| --- | --- | -------------- | ------------- | -------------- | --- |
Figure 4: Recall of the proposed method on unauthorized-only scenarios. Right-side annotations report the mean number
| of positive | requests per seed.            |     |     |     |               |
| ----------- | ----------------------------- | --- | --- | --- | ------------- |
| Siqi Lin et | al.: Preprintsubmittedtoarxiv |     |     |     | Page 42 of 57 |

Cross-Evidence Authorization State Learning
9.5.1. Object-LevelUnauthorizedAccess
Theproposedmethodachieved100.00%recallinthehorizontalBOLA,cross-tenantobjectreference,andvertical
actionescalationscenarios.
ThehorizontalBOLAscenarioevaluatesunauthorizedaccesstoanothersubject’sobjectwithinthesametenant.
Thecross-tenantscenarioevaluatesrequeststhatreuselocalobjectidentifiersacrossdifferenttenantnamespaces.The
verticalactionescalationscenarioexaminesrequestsinwhichthesubjectattemptsanactionthatisnotsupportedby
thecorrespondingauthorizationrelation.
Theresultsindicatethatthecompositeauthorizationrelationkeyprovideseffectiveisolationundertheevaluated
tenant,subject,object,andactioncombinations.
The low-frequency and high-volume enumeration scenarios also achieved 100.00% recall. This suggests that
the proposed method can identify unauthorized relations without depending exclusively on a high request-volume
threshold.
Importantly,thelow-frequencyenumerationresultindicatesthatobject-levelauthorizationevidencecanidentify
suspiciousrequestsevenwhentherequestpatterndoesnotexhibitsubstantialenumerationvolume.
9.5.2. EvidenceSufficiencyandCold-StartBehavior
Thelegitimatetwo-independent-sourcescenarioanddelegatedtwo-sourceaccessscenariobothachievedafalse-
positiverateof0.00%.
Thisresultindicatesthatthemethodcanrecognizelegitimateauthorizationrelationswhensufficientindependent
evidenceisavailable.Inparticular,delegatedaccessisnotautomaticallytreatedasinvalidmerelybecausethesubject
isnottheoriginalobjectowner.
However,thesingle-sourceandcorrelated-sourcescenariosproducedfalse-positiveratesof100.00%.Thepublic-
scopescenarioandstale-evidencescenarioexhibitedthesamebehavior.
Thecold-startandnoisy-then-confirmedscenarioseachproducedafalse-positiverateof50.00%.
These results reveal an important characteristic of the proposed state-learning mechanism. When authorization
evidenceisinsufficient,correlated,stale,oroutsidethesubject-specificscope,themethodtendstoretaintherelation
inanintermediatestateandrequestfurtherexamination.
Thisconservativebehaviorreducestheriskofincorrectlyconfirmingauthorization,butitalsoincreasesthenumber
oflegitimaterequestsrequiringreview.Therefore,evidencesufficiencyandfalse-positivereductionremainimportant
areasforfurtheroptimization.
9.5.3. RevocationandReauthorizationBehavior
Therevocationexperimentsexaminethemethod’sresponsetoauthorizationchangesovertime.
In the mid-stream revocation scenario, legitimate requests evaluated before the effective revocation produced a
false-positiverateof0.00%.
Forrequestsexplicitlygeneratedafterrevocation,themethodachieved100.00%recallanda100.00%blockrate.
Thisdistinctiondemonstratesthatthemethodcanpreservethevalidityofpreviouslyauthorizedoperationswhile
applyinganewenforcementdecisionafteratrustedrevocationevent.
The reauthorization mechanism is additionally examined by the mechanism-level regression tests. A trusted
reauthorization event does not automatically restore superseded positive support. Instead, the relation must obtain
newcorroboratingevidencebeforeitcanreturntotheConfirmedstate.
Theseobservationssupporttheuseofauthorizationlifecyclemanagementratherthanapermanentbinaryallow-
or-denyrepresentation.
Siqi Lin et al.: Preprintsubmittedtoarxiv Page 43 of 57

|     |     | Cross-Evidence | Authorization | State Learning |     |
| --- | --- | -------------- | ------------- | -------------- | --- |
Figure 5: Unauthorized-relation pollution rate across the baseline, ablation, and proposed methods. Values are means
| across five | independent seeds; error      | bars denote sample | standard | deviations. |               |
| ----------- | ----------------------------- | ------------------ | -------- | ----------- | ------------- |
| Siqi Lin et | al.: Preprintsubmittedtoarxiv |                    |          |             | Page 44 of 57 |

Cross-Evidence Authorization State Learning
9.6. ParserandMechanismValidation
Theparserbenchmarkevaluatestheconfiguredobject-identifierextractionrulesindependentlyoftheauthorization-
statelearningmechanism.
A total of 3,300 test cases were generated, covering URI path identifiers, query parameters, JSON scalar
fields, JSON batch fields, malformed JSON, missing identifiers, generic identifier rejection, and duplicate-identifier
deduplication.
Table21summarizestheaggregateresults.
Theparserachieved100.00%exact-matchaccuracyundertheconfiguredtestcases.Nofalseobjectidentifiersor
missedexpectedidentifierswererecorded.
This result validates the extraction rules for the supported input formats. It does not imply that the parser can
automatically recognize arbitrary object identifiers in previously unseen application schemas. Application-specific
fieldmappingsremainnecessarywhenresourceidentifiersarerepresentedusingnon-standardnamesornesteddata
structures.
Themechanism-levelregressionsuitealsopassedall10tests.Thesetestscoveredprovenanceindependence,direct-
operationquarantine,quarantinereleaseafterindependentcorroboration,staleevidencehandling,explicitrevocation,
reauthorization, tenant and action isolation, public-scope evidence handling, provenance rollback, and low-quality
evidencerejection.
Inaddition,all45dataset-integritycheckspassedacrossthefiveindependentruns.Thesecheckscoveredrequest
identifieruniqueness,opaquesubjectidentifiers,chronologicaleventordering,ground-truthisolation,evidence-stream
separation, HTTP response consistency, and the absence of externally generated positive authorization evidence for
initiallyunauthorizedrelations.
Together,theseresultsprovideimplementation-levelevidencethatthemaincomponentsoperateaccordingtotheir
configuredexperimentalrules.
9.7. DiscussionofResearchQuestions
TheexperimentalresultsprovidedifferentlevelsofsupportfortheresearchquestionsintroducedinSection8.1.
RQ1:Detectionaccuracyunderheterogeneousauthorizationevidence.
The proposed method achieved 100.00% recall across the aggregate benchmark and an F1-score of 56.63%.
However, its false-positive rate was 33.65%. The results demonstrate that the method can identify the unauthorized
requestsinthecontrolledbenchmark,buttheyalsorevealtheoperationalcostassociatedwithinsufficientauthorization
evidence.
RQ2:Comparisonwithbaselinemethods.
TheproposedmethodachievedthehighestF1-scoreandMCCamongthesevenevaluatedmethods.Inparticular,
itoutperformedthefrequency-basedandbinaryAllowSetbaselinesinrecall.Nevertheless,BinaryAllowSetachieved
higherprecisionandalowerfalse-positiverate.Thecomparisonthereforeindicatesatrade-offbetweenconservative
authorization-stateassessmentandtheminimizationofriskalerts.
RQ3:Effectivenessofprovenanceindependenceandquarantine.
Thecompletemethodachievedapollutionrateof0.00%,whereasbothcorrespondingablationmethodsreached
100.00%.Thisresultsupportstheimportanceofprovenance-awareaggregationandevidencequarantineinpreventing
unauthorizedrelationsfrombeingpromotedinthecontrolledbenchmark.
RQ4:Behaviorunderauthorizationlifecycleandattackscenarios.
Theproposedmethodachieved100.00%recallintheevaluatedhorizontalBOLA,cross-tenantreference,action
escalation, and enumeration scenarios. It also blocked all explicitly generated post-revocation requests. However,
legitimate requests with insufficient or unreliable evidence frequently received a Review decision. This behavior
confirmsthatauthorization-stateuncertaintyremainsanimportantfactorintheoveralldetectionresults.
RQ5:Reliabilityofobject-identifierextraction.
Theconfiguredparserachieved100.00%exact-matchaccuracyacross3,300testcases.Thisprovidesevidencethat
thecurrentextractionrulescorrectlyprocessthesupportedURI,query,andJSONformats.Broadervalidationagainst
independentlyimplementedAPIschemasisstillrequired.
9.8. ThreatstoValidityandLimitations
The benchmark is generated by a deterministic simulator. Its authorization graph and ground-truth labels are
internallyconsistentbyconstruction,buttheyarenotderivedfromindependentlyannotatedproductiontraffic.Thefive
Siqi Lin et al.: Preprintsubmittedtoarxiv Page 45 of 57

Cross-Evidence Authorization State Learning
Table 21
Object-identifier extraction results.
Metric Result
Test cases 3,300
Exact matches 3,300
Exact-match rate 100.00%
Precision 100.00%
Recall 100.00%
randomseedsrepeattheexperimentsunderdifferentrandominitializations;theydonotrepresentfiveindependently
developedapplications.Theevaluationthereforemeasuresthebehaviorandrepeatabilityoftheproposedmechanisms
withinthecurrentbenchmark,ratherthantheirgeneralizationacrossWebapplications.
Theprototypealsousesconfiguredobject-extractionrules,evidence-sourcemappings,andevidence-qualityvalues.
Actualapplicationsmayexposeidentifiersthroughdifferentrequeststructuresandresponseformats,whilethesubject
scope of returned collections may be difficult to determine from traffic alone. The quality of the learned relations
consequentlydependsontheaccuracyofthesemappingsandontheabilitytoidentifydependenciesamongevidence
sources.
ThereportedclassificationmetricscountbothReviewandBlockaspositiveriskalerts.The100.00%recalltherefore
measures detection coverage under this definition; it is not the proportion of unauthorized requests automatically
blocked.Thefalse-positiverateof33.65%andreviewrateof43.74%alsoindicatethatthecurrentconfigurationcan
createasubstantialreviewworkload.Theevaluationdoesnotincludeend-to-endproxylatency,throughput,CPUor
memoryconsumption,ormulti-instancebehavior.
Theexperimentswereconductedonthesyntheticbenchmarkanddidnotincludeindependentlydeployedthird-
partyapplicationssuchasOWASPcrAPIorVAmPI.Evaluatingtheseapplicationsrequirescontrolledtestaccounts,
independently verified permission matrices, and application-side authorization ground truth. These considerations
definethescopeofthepresentresultsandinformthenextstageofvalidation.
9.9. Summary
This section evaluated the proposed cross-evidence authorization-state learning method using five deterministic
syntheticbenchmarkrunscomprising64,400requests.
The proposed method achieved an aggregate recall of 100.00%, an F1-score of 56.63%, and an MCC of 0.512.
Its unauthorized relation pollution rate was 0.00%, compared with 100.00% for the evaluated evidence-promotion
ablations.
Scenario-level results demonstrated effective identification of the evaluated object-level authorization violations
and correct handling of trusted post-revocation requests. The parser and mechanism regression tests also achieved
completesuccessundertheirconfiguredtestconditions.
Atthesametime,thefalse-positiverateof33.65%andreviewrateof43.74%indicatethatinsufficientauthorization
evidencecangeneratesubstantialadditionalreviewworkload.
Overall,theexperimentsprovidecontrolledevidencesupportingthefeasibilityofprovenance-awarecross-evidence
authorization-state learning. They also identify false-positive reduction, evidence calibration, and independent real-
applicationvalidationasnecessarydirectionsforfurtherinvestigation.
10. AblationandSensitivityAnalysis
10.1. AnalysisProtocol
This section further investigates the contribution of individual mechanisms and the sensitivity of the proposed
cross-evidenceauthorization-statelearningmethodtoitsconfigurationparameters.
Theanalysisconsistsoftwoparts.First,mechanismablationexaminestheeffectsofremovingprovenanceinde-
pendenceandevidencequarantine.Second,parametersensitivityanalysisevaluateshowchangesinevidence-quality
requirements,authorization-confirmationthresholds,independent-sourcerequirements,andtemporalparametersaffect
detectionperformance.
Siqi Lin et al.: Preprintsubmittedtoarxiv Page 46 of 57

Cross-Evidence Authorization State Learning
Table 22
Performance changes caused by removing individual mechanisms.
Configuration Δ Recall (pp) Δ F1 (pp) Δ FPR (pp) Δ MCC Pollution rate (%)
Without provenance independence -44.83 -2.43 -23.02 -0.073 100.00
Without evidence quarantine -44.83 -7.12 -18.79 -0.139 100.00
The ablation experiments reuse the benchmark results described in Section 9. The sensitivity experiments use
the same five random seeds, ranging from 20261030 to 20261034. For each parameter setting, the original request
and evidence streams are generated once and reused without modification. Only the specified runtime parameter is
changed.
A one-factor-at-a-time evaluation strategy is adopted. This design isolates the effect of each parameter while
keeping the remaining configuration unchanged. Six parameters are investigated, resulting in 18 parameter settings
and90seed-settingevaluations.
The baseline configuration follows the implementation in Section 7. Its principal parameters are a minimum
evidence quality of 0.60, a confirmation threshold of 0.75, an independent-group threshold of 0.60, a minimum of
two independent provenance groups, a relation time-to-live (TTL) of 100000 simulator time units, and a temporal
decaycoefficientof10−6.
Forthetemporaldecayexperiment,therelationTTLisfixedat150000simulatortimeunits.Thissettingallows
theeffectofexponentialdecaytobeexaminedindependentlyofhardrelationexpiration.
Allreportedsensitivitymetricsarecalculatedasthemeanandsamplestandarddeviationacrossthefiveindependent
seeds.
10.2. MechanismAblationAnalysis
The proposed method incorporates two principal safeguards: provenance independence and positive-evidence
quarantine.Toinvestigatetheirindividualcontributions,twoablationconfigurationsareevaluated.
The first configuration removes provenance-independence control while retaining the remaining cross-evidence
mechanisms.Theseconddisablesevidencequarantinewhilepreservingtheothercomponents.
Table22summarizesthechangesrelativetothecompleteproposedmethod.
The removal of provenance independence reduced recall by 44.83 percentage points and F1-score by 2.43
percentage points. Although the false-positive rate decreased, this reduction was accompanied by a substantial loss
inunauthorized-requestdetectioncapability.
The pollution rate reached 100.00%, indicating that all initially unauthorized relation keys in the evaluated
benchmarkwereincorrectlypromotedunderthisablationconfiguration.
This behavior is consistent with the role of provenance grouping. When repeated observations from the same
sourcelineagearecountedasseparateevidenceevents,thelearnercanaccumulateapparentlysufficientsupportwithout
obtaininggenuinelyindependentconfirmation.
The second ablation produced a larger F1-score reduction of 7.12 percentage points and an MCC reduction of
0.139.Itspollutionratealsoreached100.00%.
Without quarantine, successful direct object operations can contribute to positive authorization support without
first satisfying the independent confirmation requirements imposed by the complete mechanism. This weakens the
separationbetweenevidenceindicatingthatanoperationsucceededandevidenceestablishingthattheoperationwas
authorized.
The two mechanisms therefore provide complementary safeguards. Provenance independence controls the sta-
tistical contribution of related observations, whereas quarantine controls the admissibility and release conditions of
potentiallyself-validatingevidence.
Theresultssuggestthatneithermechanismshouldbeconsideredasubstitutefortheother.Theircombineduseis
necessarytomaintaintheintendedauthorization-statepromotionconditionsintheevaluatedbenchmark.
Siqi Lin et al.: Preprintsubmittedtoarxiv Page 47 of 57

Cross-Evidence Authorization State Learning
10.3. ParameterSensitivityAnalysis
10.3.1. MinimumEvidenceQuality
The minimum evidence-quality threshold determines whether an incoming observation can participate in
authorization-supportaggregation.
Toinvestigateitsinfluence,thethresholdisevaluatedat0.60,0.95,and0.98.
The results show that the proposed method maintains identical aggregate performance at thresholds of 0.60 and
0.95.Inbothconfigurations,theF1-scoreis56.63%,withafalse-positiverateof33.65%.
When the threshold increases to 0.98, the F1-score decreases to 30.53%, while the false-positive rate reaches
100.00%.
This change is associated with the credibility values assigned to the configured evidence sources. The object-
assignment source has a credibility of approximately 0.9798, while the subject-scoped collection source has a
credibility of approximately 0.9519. Consequently, a threshold of 0.98 rejects both sources from positive-support
aggregation.
The result demonstrates that excessively restrictive evidence-admission requirements can prevent legitimate
authorization relations from reaching the confirmed state. Although the method continues to identify unauthorized
requests,legitimaterequestsareincreasinglyassignedtothereviewstate.
Therefore,theminimumevidence-qualitythresholdshouldbecalibratedagainstthecredibilitydistributionofthe
availableapplication-specificevidencesourcesratherthanincreasedindiscriminately.
10.3.2. ConfirmationandIndependent-GroupThresholds
Theconfirmationthresholdandindependent-groupthresholdjointlydeterminewhetheraccumulatedevidenceis
sufficienttoestablishanauthorizationrelation.
Theconfirmationthresholdisevaluatedat0.60,0.75,and0.9995.Theindependent-groupthresholdisevaluated
at0.50,0.60,and0.96.
Forconfirmationthresholdsof0.60and0.75,theaggregatemetricsremainunchanged.However,increasingthe
thresholdto0.9995reducestheF1-scoreto30.53%andincreasesthefalse-positiverateto100.00%.
Thisbehaviorfollowsfromthemultiplicative-complementaggregationusedbythelearner.Forthetwoconfigured
independent evidence sources, the combined positive support is approximately 0.99903. A confirmation threshold
abovethisvaluecannotbesatisfiedunderthebaselineevidence-qualityconfiguration.
A similar effect is observed when the independent-group threshold is increased to 0.96. The credibility of the
subject-scoped collection source is approximately 0.9519 and therefore cannot satisfy the group-level requirement.
Therelationconsequentlyfailstoaccumulatetherequiredtwoqualifyingindependentgroups.
These results indicate that the two thresholds control different aspects of authorization confirmation. The
confirmationthresholdconstrainsaggregatesupport,whereasthegroupthresholdconstrainstheeffectivecontribution
ofindividualprovenancegroups.
Bothparametersmustthereforebecalibratedjointlywiththeavailableevidence-qualitydistribution.
10.3.3. MinimumNumberofIndependentEvidenceGroups
Theminimumnumberofindependentprovenancegroupsdirectlydetermineshowmanydistinctevidencelineages
arerequiredbeforeanauthorizationrelationcanbeconfirmed.
Threeconfigurationsareevaluated:one,two,andthreeindependentgroups.
When the requirement is reduced to one group, the F1-score increases to 74.06%, while the false-positive rate
decreasesto15.39%.Thereviewratealsodecreasesfrom43.74%to28.77%.
However, this apparent improvement in classification performance comes at the expense of the intended
independent-sourceconfirmationrequirement.Single-sourceandcorrelated-sourceobservationscannowsatisfythe
confirmationcondition.
Whentherequirementisincreasedtothreegroups,theF1-scoredecreasesto30.53%,andthefalse-positiverate
reaches100.00%.Theconfiguredlegitimateevidenceprofilesgenerallyprovideonlytwoindependentsources,making
theconfirmationrequirementunattainablefortheserelations.
The baseline requirement of two independent groups therefore represents the configuration consistent with the
evidencestructuredefinedinthecurrentbenchmark.
It is important to distinguish the observed classification improvement at one group from an improvement in
securityassurance.Thecurrentsyntheticattackgeneratordoesnotinjectindependentlyfabricated,non-directpositive
Siqi Lin et al.: Preprintsubmittedtoarxiv Page 48 of 57

Cross-Evidence Authorization State Learning
authorizationevidenceintounauthorizedrelations.Direct-operationevidenceremainsquarantined.Consequently,the
zero pollution rate observed in this particular parameter sweep does not establish that a one-group configuration is
resistanttomoregeneralevidence-poisoningattacks.
The results instead demonstrate that reducing the number of required independent groups improves legitimate-
relationcoverageunderthecurrentdatadistribution,whileweakeningtheevidence-independenceconstraint.
10.3.4. RelationTime-to-Live
TherelationTTLdetermineshowlongpreviouslyaccumulatedpositiveauthorizationsupportremainstemporally
valid.
Threevaluesareevaluated:50000,100000,and150000simulatortimeunits.
TheresultsshowthatTTLvaluesof50000and100000produceidenticalaggregateperformance.At150000,the
F1-scoreincreasesto60.43%,andthefalse-positiveratedecreasesto28.78%.
The difference is primarily associated with the stale-evidence scenario. Under the original configuration, the
corresponding positive observations are older than the configured TTL and therefore cannot establish an active
confirmedrelation.
IncreasingtheTTLto150000placestheseobservationswithintheconfiguredvaliditywindow.Asaresult,some
previouslyunconfirmedlegitimaterelationscanagainsatisfytheconfirmationcondition.
Althoughthisreducesfalse-positivealertsinthecurrentbenchmark,alongerTTLalsoextendstheperiodduring
whichhistoricalauthorizationevidencecanremainvalid.
Consequently,anincreaseinF1-scoredoesnotnecessarilyimplystrongerauthorizationsecurity.Inrealdeploy-
ments, TTL selection must account for permission-change frequency, object ownership transfer, temporary access
expiration,andthereliabilityofhistoricalevidence.
10.3.5. TemporalDecayRate
Thetemporaldecaycoefficientcontrolshowrapidlytheeffectivecontributionofhistoricalevidencedecreasesover
time.
Toisolateexponentialdecayfromhardexpiration,theTTLisfixedat150000simulatortimeunitswhilethedecay
coefficientisvariedamong0,10−6,and10−5.
At decay coefficients of 0 and 10−6, the F1-score remains 60.43%. When the coefficient increases to 10−5, the
F1-scoredecreasesto56.63%,andthefalse-positiverateincreasesto33.65%.
Theobservedchangeisconsistentwiththeexponentialdecayfunction:
𝑤(𝑡)=𝑤 exp(−𝜆Δ𝑡), (107)
0
where𝑤 denotestheoriginalevidenceweight,𝜆isthedecaycoefficient,andΔ𝑡representstheelapsedsimulator
0
time.
For stale observations, a larger decay coefficient reduces the effective group weights. When these weights fall
belowtheindependent-groupthreshold,thecorrespondingevidencegroupsnolongercontributetotheconfirmation
requirement.
Thisresultdemonstratesthattemporaldecayandgroup-levelcredibilitythresholdsjointlydeterminethepersistence
ofauthorizationsupport.
The decay coefficient should therefore be selected according to the expected lifetime of authorization evidence
ratherthantreatedasanindependentoptimizationparameter.
10.4. OverallSensitivityResults
Table23summarizesall18parametersettingsevaluatedinthesensitivityexperiments.
Figure6providesavisualcomparisonoftheF1-scoreandfalse-positiverateunderthedifferentparametersettings.
Siqi Lin et al.: Preprintsubmittedtoarxiv Page 49 of 57

Cross-Evidence Authorization State Learning
Table 23
Parameter sensitivity results across five independent seeds. Values are mean ± standard deviation (%).
Parameter Setting F1 Recall FPR Review Pollution
Minimumevidencequality 0.60 56.63±0.72 100.00±0.00 33.65±0.69 43.74±0.60 0.00±0.00
Minimumevidencequality 0.95 56.63±0.72 100.00±0.00 33.65±0.69 43.74±0.60 0.00±0.00
Minimumevidencequality 0.98 30.53±0.25 100.00±0.00 100.00±0.00 98.14±0.17 0.00±0.00
Confirmationthreshold 0.60 56.63±0.72 100.00±0.00 33.65±0.69 43.74±0.60 0.00±0.00
Confirmationthreshold 0.75 56.63±0.72 100.00±0.00 33.65±0.69 43.74±0.60 0.00±0.00
Confirmationthreshold 0.9995 30.53±0.25 100.00±0.00 100.00±0.00 98.14±0.17 0.00±0.00
Independent-groupthreshold 0.50 56.63±0.72 100.00±0.00 33.65±0.69 43.74±0.60 0.00±0.00
Independent-groupthreshold 0.60 56.63±0.72 100.00±0.00 33.65±0.69 43.74±0.60 0.00±0.00
Independent-groupthreshold 0.96 30.53±0.25 100.00±0.00 100.00±0.00 98.14±0.17 0.00±0.00
Minimumindependentgroups 1 74.06±0.97 100.00±0.00 15.39±0.65 28.77±0.55 0.00±0.00
Minimumindependentgroups 2 56.63±0.72 100.00±0.00 33.65±0.69 43.74±0.60 0.00±0.00
Minimumindependentgroups 3 30.53±0.25 100.00±0.00 100.00±0.00 98.14±0.17 0.00±0.00
RelationTTL 50000 56.63±0.72 100.00±0.00 33.65±0.69 43.74±0.60 0.00±0.00
RelationTTL 100000 56.63±0.72 100.00±0.00 33.65±0.69 43.74±0.60 0.00±0.00
RelationTTL 150000 60.43±0.53 100.00±0.00 28.78±0.43 39.74±0.37 0.00±0.00
Decayrate 0 60.43±0.53 100.00±0.00 28.78±0.43 39.74±0.37 0.00±0.00
Decayrate 10−6 60.43±0.53 100.00±0.00 28.78±0.43 39.74±0.37 0.00±0.00
Decayrate 10−5 56.63±0.72 100.00±0.00 33.65±0.69 43.74±0.60 0.00±0.00
Siqi Lin et al.: Preprintsubmittedtoarxiv Page 50 of 57

|     |     | Cross-Evidence | Authorization | State Learning |     |
| --- | --- | -------------- | ------------- | -------------- | --- |
Figure6:F1-scoreandfalse-positiverateundersixparametersweeps.Errorbarsdenotesamplestandarddeviationsacross
| five independent | seeds; dotted                 | vertical | lines mark the baseline | settings. |               |
| ---------------- | ----------------------------- | -------- | ----------------------- | --------- | ------------- |
| Siqi Lin et      | al.: Preprintsubmittedtoarxiv |          |                         |           | Page 51 of 57 |

Cross-Evidence Authorization State Learning
Theresultsrevealthreemaincharacteristics.
First,theproposedmethodexhibitsarelativelystableoperatingregionarounditsbaselineconfiguration.Moderate
changes in minimum evidence quality, confirmation threshold, and independent-group threshold do not alter the
aggregateresults.However,oncethethresholdsexceedthecredibilityorsupportavailablefromtheconfiguredevidence
sources,theperformancedeterioratessharply.
Second,theminimumnumberofindependentgroupshasasubstantialinfluenceonlegitimateauthorization-state
confirmation.Reducingtherequirementimprovesclassificationperformance,whereasincreasingitbeyondthenumber
ofavailableindependentsourcespreventslegitimaterelationsfromreachingtheconfirmedstate.
Third, temporal parameters affect the interpretation of historical evidence. A longer TTL can retain previously
expiredauthorizationsupport,whileahigherdecaycoefficientreducestheeffectivecontributionofolderobservations.
These parameters should therefore be configured together with the expected authorization lifecycle of the target
application.
The pollution rate remained at 0.00% across all sensitivity settings. This result is consistent with the current
benchmark’s attack-evidence construction, in which unauthorized relations do not receive independently fabricated
positiveevidenceanddirect-operationobservationsremainsubjecttoquarantine.Itshouldnotbeinterpretedasproof
thateveryparameterconfigurationprovidesequivalentresistancetoarbitraryevidencepoisoning.
10.5. ImplicationsforParameterConfiguration
Thesensitivityexperimentsprovideseveralpracticalimplicationsforconfiguringtheproposedmethod.
Theminimumevidence-qualitythresholdshouldremainbelowthecredibilityoflegitimateevidencesourcesthat
arerequiredforauthorizationconfirmation.Excessivelyhighthresholdsmayrejectotherwisevalidobservationsbefore
theycancontributetosupportaggregation.
Theconfirmationthresholdshouldbeselectedaccordingtothemaximumsupportthattheexpectedcombination
of independent sources can provide. A threshold that cannot be reached under the configured evidence distribution
resultsinpersistentcandidatestatesandincreasedreviewworkload.
The minimum independent-group requirement should reflect the actual independence of the available evidence
sources.Althoughreducingtherequirementcanimproveclassificationmetrics,itweakenstheintendedresistanceto
correlatedobservations.Thebaselinerequirementoftwoindependentgroupsisretainedforthecurrentmethod.
TherelationTTLanddecaycoefficientshouldbeconfiguredaccordingtotheexpectedlifetimeofauthorization
evidence. Historical observations should not remain authoritative indefinitely, particularly in applications involving
temporarypermissions,frequentlytransferredobjects,orrapidlychangingownershiprelations.
Finally, the sensitivity analysis uses a one-factor-at-a-time design. Although it identifies the individual effects
oftheinvestigatedparameters,itdoesnotfullycharacterizeinteractionsamongallconfigurationvariables.Alarger
factorialexperimentwouldberequiredtoestimatetheseinteractionsandidentifyanapplication-independentparameter
configuration.
10.6. Summary
Thissectioninvestigatedthecontributionsofprovenanceindependenceandevidencequarantine,togetherwiththe
sensitivityoftheproposedmethodtosixconfigurationparameters.
The ablation results showed that removing either provenance independence or evidence quarantine increased
unauthorized relation pollution to 100.00% in the controlled benchmark. Both mechanisms therefore contribute to
maintainingreliableauthorization-stateupdates.
The parameter experiments demonstrated that moderate threshold changes can preserve the original detection
performance,whereasexcessivelyrestrictiveconfirmationrequirementssubstantiallyincreasefalse-positivealertsand
reviewworkload.
Reducingtheminimumnumberofindependentevidencegroupsimprovedtheclassificationmetricsinthecurrent
syntheticbenchmark,butweakenedtheintendedevidence-independenceconstraint.Similarly,increasingrelationTTL
reducedfalse-positivealertsinthestale-evidencescenariobutextendedthevalidityofhistoricalauthorizationsupport.
Overall,theresultsdemonstratethattheeffectivenessofcross-evidenceauthorization-statelearningdependsnot
onlyontheindividuallearningmechanismsbutalsoontherelationshipbetweenevidencequality,sourceindependence,
confirmationrequirements,andtemporalvalidity.
Thesefindingsprovideabasisfordiscussingtheapplicability,limitations,anddeploymentconsiderationsofthe
proposedmethodinthefollowingsection.
Siqi Lin et al.: Preprintsubmittedtoarxiv Page 52 of 57

Cross-Evidence Authorization State Learning
11. Discussion
11.1. InterpretationoftheExperimentalFindings
The experimental results provide evidence that cross-evidence authorization-state learning can improve the
detection of object-level authorization violations under the controlled conditions considered in this study. However,
theresultsalsorevealanimportanttrade-offbetweendetectioncoverageandfalse-positivecontrol.
Theproposedmethodachievedameanrecallof100.00%,anF1-scoreof56.63%,andanMCCof0.512acrossfive
independentsyntheticruns.Itsfalse-positiveratewas33.65%.Comparedwiththeevaluatedbaselines,theproposed
method achieved the highest F1-score and MCC while maintaining complete recall under the benchmark’s alert
classificationrule.
Thisresultshouldbeinterpretedtogetherwiththedecisiondistribution.Intheevaluation,bothReviewandBlock
are treated as positive risk predictions, whereas Allow is treated as a negative prediction. Consequently, a request
assignedtoReviewcontributestorecalleventhoughithasnotbeenconfirmedasanattackandmaystillbeforwarded
totheupstreamapplication.
Theproposedmethodgeneratedameanreviewrateof43.74%andablockrateof1.86%.Therefore,itscomplete
recall does not indicate that all unauthorized requests were automatically blocked. Instead, it demonstrates that the
methodconservativelyidentifiestheevaluatedunauthorizedrequestsforeitherfurtherinspectionorenforcement.
The comparison with the Binary AllowSet baseline illustrates this trade-off. Binary AllowSet achieved a higher
precision of 65.28% and a lower false-positive rate of 3.83%, but its recall was only 32.75%. It therefore provides a
morerestrictivedecisionboundarybutmissesasubstantialproportionofunauthorizedrequests.
Theproposedmethodadoptsadifferentoperatingpoint.Itprioritizesidentifyingpotentiallyunauthorizedrelations
while preserving uncertainty through the Review state. This behavior is appropriate for a supplementary runtime
monitoringcomponent,particularlywhenfalsenegativeshaveahighersecuritycostthanadditionalreviewoperations.
Nevertheless,theobservedfalse-positiverateindicatesthatthecurrentconfirmationanddecisionpoliciesrequire
furthercalibrationbeforethemethodcanbeusedforautomaticenforcementinproductionenvironments.
11.2. ImportanceofProvenance-AwareEvidenceAggregation
A central challenge in traffic-side authorization learning is determining whether multiple observations represent
genuinelyindependentevidence.
Repeated successful requests may appear to provide increasingly strong support for an authorization relation.
However,theserequestsmayoriginatefromthesamesession,response,collectionoperation,orupstreamdatasource.
Treatingsuchobservationsasindependentcanartificiallyincreaseauthorizationconfidence.
Theproposedmethodaddressesthisproblembygroupingobservationsaccordingtotheirprovenanceroots.Within
each group, the learner retains the maximum effective positive and negative weights instead of summing repeated
observations. This prevents repeated events from the same lineage from independently satisfying the confirmation
requirement.
Theablationresultssupporttheimportanceofthismechanism.Removingprovenanceindependencereducedrecall
to55.17%,whiletheunauthorizedrelationpollutionratereached100.00%inthecorrespondingcontrolledexperiment.
Theresultindicatesthatevidencequantityaloneisinsufficientforreliableauthorizationinference.Theoriginand
dependencystructureofevidencemustalsobeconsidered.
However,provenanceindependenceisnotequivalenttostatisticalindependence.Twoobservationswithdifferent
provenanceidentifiersmaystilldependonthesameunderlyingapplicationdatabase,authenticationservice,orbusiness
event. A production implementation must therefore construct provenance roots according to actual data-generation
dependenciesratherthanmerelyassigndifferentidentifierstodifferentobservations.
Thisdistinctionisparticularlyimportantindistributedapplications,whereseveralendpointsmayexposethesame
underlyingauthorizationinformationthroughdifferentinterfaces.
11.3. Positive-EvidenceQuarantineandStateContamination
Thesecondimportantfindingconcernstheseparationbetweensuccessfulobjectoperationsandvalidauthorization
evidence.
AsuccessfulHTTPresponsedemonstratesthattheapplicationprocessedarequestandreturnedaresponse.Itdoes
notindependentlyestablishthattherequesterwasentitledtoperformtheoperation.
Siqi Lin et al.: Preprintsubmittedtoarxiv Page 53 of 57

Cross-Evidence Authorization State Learning
ThisdistinctionisparticularlyimportantforBOLAdetectionbecausethetargetapplicationmayalreadycontain
theauthorizationdefectbeinginvestigated.Ifasuccessfulunauthorizedrequestisimmediatelyconvertedintopositive
authorizationevidence,subsequentrequestsfromthesamesubjectmaybeincorrectlyclassifiedaslegitimate.
The proposed quarantine mechanism prevents direct object-operation evidence from immediately promoting an
authorizationrelation.Suchobservationsareretainedasheldevidenceandcanonlybereleasedafterfresh,independent
evidencehasestablishedthecorrespondingrelationandthereleaseconditionsremainsatisfied.
Theablationexperimentwithoutquarantineresultedinanunauthorizedrelationpollutionrateof100.00%.This
findingdemonstratestheimportanceofseparatingoperationalsuccessfromauthorizationconfirmationintheevaluated
benchmark.
Thequarantinemechanismalsopreservestheoriginalobservationtimestampwhenheldevidenceisreleased.This
prevents delayedevidence from being treatedas newly generated evidenceand avoids unintentionally extendingthe
validityofstaleauthorizationobservations.
Importantly, quarantine does not mean that all positive evidence is discarded. Instead, evidence is retained with
itsprovenance,quality,timestamp,andreleasestatus.Thisdesignprovidesatraceablemechanismforincorporating
previouslyheldobservationswhensufficientcorroborationbecomesavailable.
The current results support this mechanism under the tested synthetic attack conditions. They do not establish
resistancetoarbitrarypoisoningstrategiesinvolvingcompromisedindependentsources,fabricatedapplicationevents,
orcoordinatedmanipulationofseveralevidencechannels.
11.4. AuthorizationLifecycleandTemporalValidity
Authorizationrelationsaredynamicratherthanpermanentpropertiesofasubjectandanobject.
Ausermayinitiallyownadocument,subsequentlytransferittoanotheruser,receivetemporarydelegatedaccess,
orloseaccessfollowinganexplicitrevocationevent.Alearnerthatmaintainsauthorizationrelationsindefinitelymay
thereforeproduceincorrectdecisionsevenifitsinitialinferencewasaccurate.
The proposed lifecycle model addresses these changes through provisional and confirmed states, contradiction
handling,revocation,reauthorization,expiration,andtemporaldecay.
The experimental mechanism tests demonstrate that trusted revocation events take precedence over previously
accumulated positive support. Reauthorization does not automatically restore the superseded authorization relation;
newindependentevidenceisrequiredbeforetherelationcanreturntotheconfirmedstate.
Thisdistinctionisimportantbecauserevocationandreauthorizationrepresentchangesintheauthorizationlifecycle
ratherthanordinaryadditionstoanevidencestream.
Thesensitivityexperimentsfurthershowthattemporalparametersinfluencethepersistenceoflearnedauthoriza-
tionrelations.IncreasingtherelationTTLcanretainpreviouslyexpiredevidence,whereasahigherdecaycoefficient
reducestheeffectivecontributionofhistoricalobservations.
Theseparametersshouldbeinterpretedinthecontextofapplication-specificpermissionlifetimes.Forexample,
a document-management application with frequent ownership transfers may require shorter authorization validity
periodsthananapplicationwithrelativelystableresourceownership.
AsingleuniversalTTLordecaycoefficientisthereforeunlikelytobeappropriateforallWebapplications.
11.5. DeploymentConsiderations
Theproposedmethodisdesignedasasupplementaryruntimecomponentratherthanareplacementforapplication-
sideaccesscontrol.
It can be positioned at a reverse proxy, API gateway, ingress controller, or another observation point where
application-layerrequestandresponseinformationisavailable.
In inline deployment, the component evaluates the authorization state established before the current request is
processed. If the request is forwarded, the corresponding response is subsequently used to update the state. This
temporalseparationpreventsthecurrentrequestfromusingitsownresponsetoestablishtheauthorizationstaterequired
foritsinitialdecision.
In passive deployment, the same learning mechanism can operate on mirrored traffic or gateway logs. This
configuration supports authorization-state learning and retrospective risk analysis without directly affecting request
forwarding.
Severaldeploymentconditionsmustneverthelessbesatisfied.
Siqi Lin et al.: Preprintsubmittedtoarxiv Page 54 of 57

Cross-Evidence Authorization State Learning
First, subject and tenant identifiers must originate from a trusted authentication or gateway component. Client-
suppliedidentityheadersmustberemovedoroverwrittenbeforetheyareusedtoconstructauthorizationrelationkeys.
Otherwise,anattackermaymanipulatethesubjectcontextandinvalidatetheassumptionsofthelearningmodel.
Second, application-specific semantic mappings are required. The current prototype supports configured URI
patterns,queryparameters,JSONobjectidentifiers,andsubject-scopedcollectionresponses.Itdoesnotautomatically
inferthemeaningofeveryendpointoreveryfieldinanarbitraryapplication.
Third, the observation component must have sufficient application-layer visibility. In deployments where TLS
is terminated upstream, the proxy must receive the relevant plaintext request and response information through an
authorized interface. If only encrypted traffic metadata is available, the extraction of object identifiers and business
outcomeswillbelimited.
Fourth,thecurrentprototypemaintainsauthorizationstatesinprocessmemory.Thisimplementationissufficient
for controlled experiments but does not provide distributed persistence, multi-instance consistency, or automatic
recovery after process termination. A production deployment would require persistent state storage, concurrency
control,eventordering,andanappropriatehigh-availabilitystrategy.
Finally,enforcementpoliciesshoulddistinguishbetweenobservation,review,andblocking.Anewlyencountered
or insufficiently supported relation should not automatically be treated as a confirmed security violation. A staged
deployment that initially records decisions, evaluates review workloads, and gradually introduces selected blocking
ruleswouldreduceoperationaldisruption.
11.6. FutureResearchDirections
TheevaluationscopedescribedinSection9.8motivatesseveraldirectionsforfurtherwork.
A priority is to evaluate the method on independently developed Web and API applications, including OWASP
crAPIandVAmPI.Suchexperimentsshouldusecontrolledtestaccountsandverifiedpermissionmatrices,withground
truthobtainedfromapplicationconfigurations,ownershiprecords,ormanuallycheckedtestcases.Thiswouldallow
themethodtobeassessedagainstapplicationbehaviorratherthanlabelsproducedbythesyntheticgenerator.
The evidence model should also be examined across resource types and interaction patterns beyond document
management. Relevant cases include hierarchical objects, delegated access, nested resources, GraphQL operations,
batchrequests,andapplication-specificactionsemantics.Improvingobjectextractionandsemanticmappingforthese
formatsispartofthiswork.
Afurtherdirectionistheevaluationofadaptiveevidencemanipulation.Coordinatedpoisoning,compromisedor
correlated sources, delayed attacks, provenance misclassification, and authorization changes during active sessions
shouldbeincludedinthetestscenarios.Evidencecredibilityandpromotionthresholdscanthenbecalibratedagainst
observedevidencedistributionsandtheoperationalcostsoffalse-positiveandfalse-negativedecisions.
Runtime evaluation should measure end-to-end latency, throughput, memory consumption, concurrency, and
consistencyacrossmultipleinstances.Persistentstatestorage,distributedeventprocessing,andfailurerecoverycan
beintroducedincrementallyandassessedunderrealisticworkloadconditions.
12. Conclusion
Thispaperpresentedacross-evidenceauthorization-statelearningmethodforruntimedetectionofBrokenObject
LevelAuthorization(BOLA)inblack-boxWebapplications.
UnlikeapproachesthatrelyprimarilyonURLpatterns,requestfrequency,binaryobjectallowlists,orindividual
successfulresponses,theproposedmethodmodelsobject-levelauthorizationasadynamicsubject–resource–object–
actionrelation.Itmaintainsauthorizationconfidenceandlifecyclestatesusingheterogeneousruntimeevidencewhile
accounting for evidence quality, provenance, source independence, and temporal validity. The method introduces
several complementary mechanisms to improve the reliability of authorization-state learning. Evidence credibility
andpolarityareevaluatedseparately,correlatedobservationsaregroupedbyprovenance,andrepeatedobservations
from the same lineage cannot independently increase confirmation support. Direct object-operation evidence is
quarantined to prevent successful but unauthorized requests from validating their own authorization relations. The
lifecyclemechanismfurthersupportsevidencerollback,explicitrevocation,reauthorization,expiration,andtemporal
confidencedecay.
A lightweight Python reverse-proxy prototype was implemented to validate the proposed approach without
modifying the target application’s source code or requiring an external database service. The prototype separates
Siqi Lin et al.: Preprintsubmittedtoarxiv Page 55 of 57

Cross-Evidence Authorization State Learning
request-time authorization decisions from response-time evidence updates and supports configurable extraction of
objectidentifiersfromURIpaths,queryparameters,andJSONrequestbodies.
The experimental evaluation used a deterministic synthetic benchmark comprising 64,400 requests, 26,858
evidenceevents,and16,100authorizationrelationrecordsacrossfiveindependentrandomseeds.Theproposedmethod
achievedameanprecisionof39.50%,recallof100.00%,F1-scoreof56.63%,false-positiverateof33.65%,andMCC
of0.512.Italsoachieveda0.00%unauthorizedrelationpollutionrateundertheevaluatedbenchmarkconditions.The
ablation experiments further demonstrated that removing provenance independence or positive-evidence quarantine
resulted in a 100.00% unauthorized relation pollution rate. The sensitivity analysis showed that authorization-state
confirmation depends strongly on the relationship between evidence credibility, independent-source requirements,
confirmationthresholds,andtemporalvalidity.
These findings suggest that reliable runtime authorization learning requires more than accumulating successful
access observations. It requires explicit control over evidence origin, independence, admissibility, and lifecycle
transitions. The results also expose a trade-off between detection coverage and false-positive control. Because both
ReviewandBlockarecountedaspositiveriskalerts,thereported100.00%recallmeasuresdetectioncoveragerather
than automatic blocking. The false-positive rate and review workload indicate that decision calibration remains
important.
The evaluation scope and validity considerations are discussed in Section 9.8. Further work will extend the
evaluationtoindependentlydevelopedapplicationsandmorevariedruntimeconditions.Overall,thisstudyestablishes
areproducibleframeworkforlearningdynamicobject-levelauthorizationstatesfromruntimetrafficandprovidesan
initial experimental basis for investigating provenance-aware, contamination-resistant BOLA detection in black-box
Webapplications.
Dataavailability
The dataset supporting this study is publicly available on Zenodo at https://doi.org/10.5281/zenodo.
23830403.Itincludesthesyntheticrequestrecords,authorizationevidence,ground-truthrelations,predictionresults,
andexperimental summaries. Thedataset isreleased underthe CreativeCommons Attribution-NonCommercial4.0
InternationalLicense(CCBY-NC4.0).
References
Atlidakis,V.,Godefroid,P.,Polishchuk,M.,2019. RESTler:StatefulRESTAPIfuzzing,in:Proceedingsofthe41stInternationalConferenceon
SoftwareEngineering,IEEE/ACM.pp.748–758.doi:10.1109/ICSE.2019.00083.
Bau,J.,Bursztein,E.,Gupta,D.,Mitchell,J.C.,2010. Stateoftheart:Automatedblack-boxwebapplicationvulnerabilitytesting,in:2010IEEE
SymposiumonSecurityandPrivacy,IEEE.pp.332–345.doi:10.1109/SP.2010.27.
Cova,M.,Balzarotti,D.,Felmetsger,V.,Vigna,G.,2007. Swaddler:Anapproachfortheanomaly-baseddetectionofstateviolationsinweb
applications,in:RecentAdvancesinIntrusionDetection,Springer,Berlin,Heidelberg.pp.63–86.doi:10.1007/978-3-540-74320-0_4.
Doupé,A.,Cova,M.,Vigna,G.,2010.Whyjohnnycan’tpentest:Ananalysisofblack-boxwebvulnerabilityscanners,in:DetectionofIntrusions
andMalware,andVulnerabilityAssessment,Springer,Berlin,Heidelberg.pp.111–131.doi:10.1007/978-3-642-14215-4_7.
Felmetsger,V.,Cavedon,L.,Kruegel,C.,Vigna,G.,2010.Towardautomateddetectionoflogicvulnerabilitiesinwebapplications,in:Proceedings
ofthe19thUSENIXSecuritySymposium,USENIXAssociation,Washington,DC,USA.pp.143–160. URL:https://www.usenix.org/
legacy/events/sec10/tech/full_papers/Felmetsger.pdf.
Fong,P.W.L.,2011. Relationship-basedaccesscontrol:Protectionmodelandpolicylanguage,in:ProceedingsoftheFirstACMConferenceon
DataandApplicationSecurityandPrivacy,AssociationforComputingMachinery,NewYork,NY,USA.pp.191–202.doi:10.1145/1943513.
1943539.
Hu,V.C.,Ferraiolo,D.F.,Kuhn,D.R.,Schnitzer,A.,Sandlin,K.,Miller,R.,Scarfone,K.,2014.GuidetoAttributeBasedAccessControl(ABAC)
DefinitionandConsiderations. NISTSpecialPublication800-162.NationalInstituteofStandardsandTechnology.Gaithersburg,MD,USA.
doi:10.6028/NIST.SP.800-162.includesupdatesasofAugust2,2019.
Huang,Y.,Shi,C.,Lu,J.,Li,H.,Meng,H.,Li,L.,2024.Detectingbrokenobject-levelauthorizationvulnerabilitiesindatabase-backedapplications,
in:Proceedingsofthe2024ACMSIGSACConferenceonComputerandCommunicationsSecurity,AssociationforComputingMachinery,New
York,NY,USA.pp.2934–2948.doi:10.1145/3658644.3690227.
Lin,S.,Luo,Y.,Zhu,Z.,Wang,Y.,Qiu,B.,2026. Anon-intrusivetrafficanalysisframeworkforauthorizationriskdetectionandcoordinated
responseinwebapplications.doi:10.48550/arXiv.2607.16754.arXivpreprint.
Martin-Lopez,A.,Segura,S.,Ruiz-Cortés,A.,2021. RESTest:Automatedblack-boxtestingofRESTfulWebAPIs,in:Proceedingsofthe30th
ACMSIGSOFTInternationalSymposiumonSoftwareTestingandAnalysis,AssociationforComputingMachinery,NewYork,NY,USA.pp.
682–685.doi:10.1145/3460319.3469082.
OWASP Foundation, 2023. API1:2023 Broken Object Level Authorization. OWASP API Security Top 10. URL: https://owasp.org/
API-Security/editions/2023/en/0xa1-broken-object-level-authorization/.
Siqi Lin et al.: Preprintsubmittedtoarxiv Page 56 of 57

Cross-Evidence Authorization State Learning
Park, J., Sandhu, R., 2004. The UCONABC usage control model. ACM Transactions on Information and System Security 7, 128–174.
doi:10.1145/984334.984339.
Sandhu,R.S.,Coyne,E.J.,Feinstein,H.L.,Youman,C.E.,1996.Role-basedaccesscontrolmodels.Computer29,38–47.doi:10.1109/2.485845.
SantosFilho,A.,Rodríguez,R.J.,Feitosa,E.L.,2025.Automatedbrokenobject-levelauthorizationattackdetectioninRESTAPIsthroughOpenAPI
tocoloredpetrinetstransformation.InternationalJournalofInformationSecurity24.doi:10.1007/s10207-024-00970-5.
Zhang,M.,Arcuri,A.,2023. OpenproblemsinfuzzingRESTfulAPIs:Acomparisonoftools. ACMTransactionsonSoftwareEngineeringand
Methodology32,1–45.doi:10.1145/3597205.
Zuo,C.,Zhao,Q.,Lin,Z.,2017. AuthScope:Towardsautomaticdiscoveryofvulnerableauthorizationsinonlineservices,in:Proceedingsofthe
2017ACMSIGSACConferenceonComputerandCommunicationsSecurity,AssociationforComputingMachinery,NewYork,NY,USA.pp.
799–813.doi:10.1145/3133956.3134089.
Siqi Lin et al.: Preprintsubmittedtoarxiv Page 57 of 57

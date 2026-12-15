> 원본: BacAlarm_2512.19997.pdf, 변환: markitdown, 2026-12-13

1
BacAlarm: Mining and Simulating Composite API
Traffic to Prevent Broken Access Control Violations
Yanjing Yang , He Zhang, Bohan Liu∗ , Jinwei Xu, Jinghao Hu, Liming Dong, Zhewen Mao, Dongxue Pan
Abstract—Broken Access Control (BAC) violations, which I. INTRODUCTION
consistentlyrankamongthetopfivesecurityrisksintheOWASP
Application Programming Interfaces (APIs) serve as the
API Security Top 10, refer to unauthorized access attempts
arising from BAC vulnerabilities, whose successful exploitation backbone of modern software systems. However, statistics
canimposesignificantrisksonexposedapplicationprogramming reveal a striking gap between their importance and security
interfaces (APIs). In recent years, learning-based methods have practices: 95% of industry professionals have encountered
demonstrated promising prospects in detecting various types
API security challenges, while only a mere 7.5% of or-
of malicious activities. However, in real-network operation and
ganizations implement dedicated measures to secure their
maintenance scenarios, leveraging learning-based methods for
BAC detection faces two critical challenges. Firstly, under the APIs [1, 2]. Broken Access Control (BAC) remains the most
RESTful API design principles, most systems omit recording pressing concern among these risks. Attackers exploit BAC
compositetrafficforperformance,andtogetherwithethicaland vulnerability to bypass authorization checks, obtain or alter
legal bans on directly testing real-world systems, this leads to a
resources belonging to other users. In severe instances, the
critical shortage of training data for detecting BAC violations.
allocation of administrative privileges may occur, potentially
Secondly, common malicious behaviors such as SQL injection
typically generate individual access traffic that is inherently compromisingentiresystems.The2023OWASPAPISecurity
anomalous. In contrast, BAC is usually composed of multiple Top10reporthighlightsitsdominance,notingthatfouroutof
correlated access requests that appear normal when examined the top five threats are directly linked to BAC violations [3].
in isolation. To tackle these problems, we introduce BacAlarm,
BAC violations are malicious API requests from attackers
an approach for establishing a BAC violation detection model
who exploit BAC vulnerabilities. Successful BAC violations
by generating and utilizing API traffic data. The BacAlarm
consists of an API Traffic Generator and a BAC Detector. can cause serious harm, especially to sensitive APIs [2, 4].
The API Traffic Generator establishes a knowledge base from This disparity highlights the crucial need for improved access
unlabeled historical logs and utilizes it to simulate composite control mechanisms in API management [5, 6].
traffic, providing training data that addresses the data scarcity
Staticanalysis[7,8,9,10]anddynamictesting[11,12]are
causedbyRESTfulAPIdesignandethicalconstraints.TheBAC
able to detect certain BAC vulnerabilities. Even though these
Detector extracts sequential and static features from simulated
data to train an ensemble-based model, providing augmented methods are effective, they still fall short in real-world sce-
protection against BAC violations. We evaluated BacAlarm on narios such as residual permission cookies after role changes
eight core function API-sets from two open-source systems with or privilege propagation via shared resources. To complement
real-world CVE vulnerabilities. Experimental results show that
static and dynamic analysis, runtime protection based on
BacAlarm outperforms current state-of-the-art invariant-based
API access request traffic1 leverages dynamic execution logs
andlearning-basedmethodswiththeF andMCCimprovingby
1
21.2% and 24.1%. Both the Generator and the Detector incor- to detect abnormal behaviors and block or delay malicious
porate algorithms we design to achieve strong effectiveness. The executions.
Generator utilizes unsupervised API extraction with accuracy Existing runtime protections are mainly divided into two
sufficient to replace manual endpoint identification, and its sim-
categories, each with its own limitations. The first is
ulation method produces high-quality labeled composite traffic.
invariant-based methods [13, 14, 15]. These methods en-
The Detector achieves effective contextual modeling through the
designed sequential features. Ablation studies further confirm tirely rely on historical traffic to identify invariants (<
thatallpartsareindispensable,asremovinganycomponentleads role,resource,action>),therebysettingrulesandestablish-
to performance degradation. ing whitelists. As a result, they impose high implementation
IndexTerms—APISecurity,BrokenAccessControl,Composite and maintenance costs. Another more promising category is
API Traffic, Anomaly Detection, Software Service Assurance
learning-basedmethods[16,17,18,19],whichfocusonsingle
API traffic and thus fail to capture dependencies across multi-
ple requests. For instance, CVE-2022-311332 demonstrates a
Correspondingauthor:BohanLiu BAC vulnerability that can be exploited by composite API
Yanjing Yang, He Zhang, Bohan Liu, Jinwei Xu, Jinghao Hu traffic. It allows cookie theft to impersonate users in API
are with State Key Laboratory of Novel Software Technology, Soft-
traffic, enabling BAC violations like deleting comments. Each
ware Institute, Nanjing University, Nanjing 210008, China (e-mail:
yj_yang@smail.nju.edu.cn; hezhang@nju.edu.cn; bohanliu@nju.edu.cn; jin- request individually appears valid, making detection difficult
wei_xu@smail.nju.edu.cn;jinghao_hu@smail.nju.edu.cn). without a composite API traffic context. This implies that
Liming Dong is with CSIRO Data 61, Australia (email: lim-
existing learning-based methods targeting single traffic are
ing.dong@data61.csiro.au);
Zhewen Mao and Dongxue Pan are with Huawei Cloud Comput-
ing Technologies Co., Ltd., China (email: maozhewen@huawei.com, pan- 1Hereafter,APIaccessrequesttrafficisreferredtoasAPItraffic.
dongxue@huawei.com) 2CVE-2022-31133.https://www.cvedetails.com/cve/CVE-2022-31133/
5202
ceD
32
]RC.sc[
1v79991.2152:viXra

2
| unable | to block | such | attacks | due to | the | lack of context- |     | violation. |     |     |     |     |     |     |
| ------ | -------- | ---- | ------- | ------ | --- | ---------------- | --- | ---------- | --- | --- | --- | --- | --- | --- |
sensitive awareness. • Model:Wedevelopadetectionmodelspecificallytarget-
To accurately capture such a context-sensitive pattern ing composite-traffic-based BAC violation.
through learning-based methods requires overcoming two Data: We construct two test datasets covering 8 func-
•
challenges. The first challenge lies in the unavailability of tionalAPIsetsfrom2realapplicationswithknownBAC
labeledcompositetrafficdata.Thisisprimarilybecauseethical vulnerabilities, along with simulated API traffic datasets.
andlegalrestrictions(e.g.,GDPR[20])preventcollectingsuch The remainder of this article is organized as follows. Sec-
| data from  | real | users [11], | while | the efficiency-oriented |          |              | design |                   |               |             |           |         |     |              |
| ---------- | ---- | ----------- | ----- | ----------------------- | -------- | ------------ | ------ | ----------------- | ------------- | ----------- | --------- | ------- | --- | ------------ |
|            |      |             |       |                         |          |              |        | tion II discusses |               | the related | work.     | Section | III | presents the |
| of RESTful | APIs | inherently  |       | hinders                 | tracking | correlations |        |                   |               |             |           |         |     |              |
|            |      |             |       |                         |          |              |        | motivation        | for designing |             | BacAlarm. | Section | IV  | presents the |
across sequential accesses [21, 22]. The second challenge proposed BacAlarm. Section V presents the experimental
| lies in the | lack | of effective |     | methods | for extracting |     | features |         |             |          |     |            |           |      |
| ----------- | ---- | ------------ | --- | ------- | -------------- | --- | -------- | ------- | ----------- | -------- | --- | ---------- | --------- | ---- |
|             |      |              |     |         |                |     |          | designs | and results | analysis | on  | evaluating | BacAlarm. | Sec- |
from composite API traffic. Existing approaches mainly fo- tion VII discusses the effectiveness of sequence features, the
| cus on single-API |     | and        | thus fail | to capture |      | the cross-request |     |             |             |          |        |           |            |         |
| ----------------- | --- | ---------- | --------- | ---------- | ---- | ----------------- | --- | ----------- | ----------- | -------- | ------ | --------- | ---------- | ------- |
|                   |     |            |           |            |      |                   |     | validity of | simulated   | data     | in BAC | violation | detection, | and the |
| dependencies      | and | behavioral |           | patterns   | that | are essential     | for |             |             |          |        |           |            |         |
|                   |     |            |           |            |      |                   |     | impact of   | integrating | BacAlarm | with   | existing  | built-in   | defense |
identifying BAC violations formed by composite API traffic. mechanisms.Finally,wepresenttheconclusionandthefuture
| As a result, | current               |     | runtime | protections | are       | incapable     | of  |         |         |     |     |     |     |     |
| ------------ | --------------------- | --- | ------- | ----------- | --------- | ------------- | --- | ------- | ------- | --- | --- | --- | --- | --- |
|              |                       |     |         |             |           |               |     | work in | Section | IX. |     |     |     |     |
| capturing    | the context-sensitive |     |         | pattern     | necessary | for detecting |     |         |         |     |     |     |     |     |
BAC violations.
|      |            |     |        |                |     |                  |     |     |     | II. RELATEDWORK |     |     |     |     |
| ---- | ---------- | --- | ------ | -------------- | --- | ---------------- | --- | --- | --- | --------------- | --- | --- | --- | --- |
| This | study aims | to  | tackle | the challenges |     | in the learning- |     |     |     |                 |     |     |     |     |
based detection of BAC violations. We present BacAlarm, an Recent research on BAC vulnerability detection spans both
anomalydetectionapproachcomprisingtwocorecomponents: developmentandruntimestages.Earlyapproachesapplystatic
anAPItrafficgeneratorandaBACdetector.TheAPItraffic analysis [7, 9, 23] or automated testing [11, 12, 24] to iden-
generator first parses API traffic logs to extract structured tify permission inconsistencies by analyzing access logic or
information, constructing a comprehensive API knowledge replaying role-specific requests. However, reliance on source
basethatcapturesthenormalbehaviorpatternsofthetargeting code or full interface coverage limits real-world applicability
system. Leveraging the API knowledge through the Retrieval- and precludes real-time protection. To address these issues,
Augmented Generation (RAG) technique, it prompts a Large recentworkshiftstowardruntimedetectionmethodsbasedon
Language Model (LLM) to produce simulated composite API realAPItraffic,whichfallintotwomaincategories:invariant-
access requests, including both benign and malicious scenar- based modeling and anomaly detection.
ios. The BAC detector further extracts bespoke sequential Invariant-based modeling extracts stable access patterns
features from the simulated traffic and then employs the from historical traffic and flags violations at runtime.
designed ensemble learning model to train a robust anomaly BLOCK [14] treats applications as stateless systems and
detection model. mines request–response transitions to infer expected access
To evaluate the effectiveness of BacAlarm, we derive flows, detecting inconsistencies that indicate access control
| eight core | function | API-sets |     | from two | open-source |     | systems |     |     |     |     |     |     |     |
| ---------- | -------- | -------- | --- | -------- | ----------- | --- | ------- | --- | --- | --- | --- | --- | --- | --- |
violations.DetLogic[25]buildsfinite-statemachinestomodel
that have been reported to contain BAC vulnerabilities in allowed state transitions and identify logic flaws that break
their respective CVE disclosures. Experimental results show access control constraints. IVD [13] extracts user–resource
that BacAlarm outperforms current State-Of-The-Art (SOTA) invariantsfromdatabaseaccesslogstoestablishnormalaccess
invariant-based and learning-based methods, achieving im- relationships, and flags any requests violating these invari-
| provements | of  | 21.2% | in F | and 24.1% | in  | MCC. | Across |     |     |     |     |     |     |     |
| ---------- | --- | ----- | ---- | --------- | --- | ---- | ------ | --- | --- | --- | --- | --- | --- | --- |
1 ants as potential access control violations. Although these
the three key phases of our approach, we further conduct methods perform well within their settings, they often require
detailed comparisons against representative candidates. In the source code, assume stateless sessions, or depend on fixed
APItrafficgenerator,ourunsupervisedAPIextractionmethod environments,whichlimittheirapplicabilityandscalabilityin
outperforms existing baselines by 3.55% in precision and modern, highly dynamic web systems.
| 9.7% in | recall, | and our | data simulation |     | approach | achieves | the |                |     |         |           |       |          |         |
| ------- | ------- | ------- | --------------- | --- | -------- | -------- | --- | -------------- | --- | ------- | --------- | ----- | -------- | ------- |
|         |         |         |                 |     |          |          |     | Learning-based |     | anomaly | detection | model | captures | API be- |
highest fidelity with the lowest cost while yielding the best havioral deviations in runtime traffic. DoubleGuard [26] en-
BACviolationdetectionperformance.InconstructingtheBAC forces per-session consistency via container isolation, but its
detector, the designed API-syntax features and composite- reliance on instrumentation limits deployment to controlled
traffictransfer-entropyfeaturesrankamongthemosteffective. environments.SENTINEL[27]buildsaccessbehaviormodels
Ablation studies confirm that removing API information, the from SQL logs to detect unauthorized database operations,
hallucination-elimination module, or our sequence features but its database-centric design limits applicability to traffic-
leads to significant performance degradation. These findings level access control violations. LogAnomaly [16] proposes a
| highlight | that simulated |     | data | using BacAlarm |     | can effectively |     |                 |     |           |           |      |        |             |
| --------- | -------------- | --- | ---- | -------------- | --- | --------------- | --- | --------------- | --- | --------- | --------- | ---- | ------ | ----------- |
|           |                |     |      |                |     |                 |     | unified anomaly |     | detection | framework | that | models | log streams |
train detection models and underscore the critical importance as semantic sequences, enabling simultaneous detection of
of detecting BAC violations by composite traffic. both sequential and quantitative anomalies in highly dynamic,
The contributions of this article are summarized as follows. large-scale systems. BRM [18] applies geometric feature met-
Method: We propose an ethical API traffic generation rics to quantify deviations in traffic behavior, but without
•
simulation method for composite API traffic in BAC semanticunderstanding,itfailstodistinguishbenignworkflow

3
variations from true violations. BACAD [19] classifies API
POST Login/?id=Alice GET usr/setting/user?id=Alice
calls through proxy-based role models to identify cross-role . . . . . . 200 OK Alice Information
access attempts, yet lacks the capacity to capture sequential Alice Some Benign Alice Alice Web Data
Operate API/?id=Alice (Authenticated)
dependencies across composite traffic.
BAC Violation
TABLEI
COMPARISONOFBACDETECTIONAPPROACHESACROSSDEVELOPMENT Bob
ANDRUNTIMESTAGES. （Malicious）
Method Stage Context Ethical Methodology POST Login/?id=Bob GET usr/setting/user?id=Bob
Sensitive Constraint† . . . . . . 200 OK Bob Information
Bob Some Benign Bob Bob Web Data
A-CHECKER[9] Dev. ✗ ✗ Rule Operate API/?id=Bob (Authenticated)
MACEDP[23] Dev. ✗ ✗ Rule (a)ModelingtheAttackScenarioofBACViolations
Active[28] Dev. ✗ ✗ Rule
Paten[10] Dev. ✗ ✗ Rule Single API Traffic View
API-MCTree[29] Test. ✗ ✗ Rule
VSF[11] Test. ✗ ✓ Fuzz GET usr/setting/user?id=Alice GET usr/setting/user?id=CookieA
BACscan[12] Test. ✓ ✗ Fuzz
IVD[13] Run. ✗ ✗ Invariant 200 OK Alice Information 200 OK Alice Information
BLOCK[14] Run. ✗ ✗ Invariant
DetLogic[25] Run. ✗ ✗ Invariant Too Similar & Hard to Detect
DoubleGuard[26] Run. ✗ ✗ Learning
SENTINEL[27] Run. ✗ ✗ Learning Composite API Traffic View
LogAnomaly[16] Run. ✓ ✗ Learning
BRM[18] Run. ✗ ✗ Learning 1: POST Login/?id=Alice
BACAD[19] Run. ✗ ✗ Learning 2 3 : : G PO ET S T u u s s r r / / u q s u r e in ry fo /s ? e id tt = in A g li ? c i e d=Alice 4: GET usr/setting/user?id=Alice
BacAlarm(Ours) Run. ✓ ✓ Learning
†Ethical Constraint indicates whether the approach can operate without Alice 200 OK ×3 Response Content Web Page 200 OK Alice Information Web Data
relying on real user data, thereby ensuring compliance with privacy and Function calls consistent with application logic
ethicalregulationsduringdeployment.
Learning-basedmethods,particularlydeeplearningmodels, Path Probing Repeated anomaly path probing
1:POST usr/setting/user?id=CookieB andillogical ID switching
have proven effective at capturing the complex, cross-request 2: POST usr/setting/user?id=CookieD
3: POST usr/setting/user?id=CookieA 4:GET usr/setting/user?id=CookieA
behavioral patterns associated with BAC violations [16, 19].
Thesemodelscanautomaticallylearnsequentialdependencies Bob Response 200 /502 /403 Web Page200 OK Alice Information Web Data
and identify intricate patterns from historical data, offering
Obvious differences & Easy to Detect
better scalability and adaptability than traditional rule-based
or invariant approaches, which rely on predefined rules and (b)DetectionDifferencesAcrossSingleandCompositeAPITrafficViews
strugglewithnewrequesttypesorevolvingtrafficpatterns.As Fig.1. MotivatingtheUseofCompositeTrafficAnalysisforReliableBAC
summarizedinTableI,althoughthesemethodseffectivelyde- ViolationDetection
tectdiversebehavioralanomalies,theytypicallyadapttofixed
a feasible opportunity, Bob successfully accesses Alice’s sen-
environments,require additional specifictools,and focusona
sitive information by sending an unauthorized request using
single request, limiting their scalability and generalization to
the stolen cookie. After completing the unauthorized access,
dynamic multi-session composite API traffic BAC violations.
he then issues several benign operations with his legitimate
CookieB to blend into benign traffic patterns and obscure the
III. MOTIVATION
preceding BAC violations. It illustrates how a malicious user
Unlike other common attacks such as injection attacks, can exploit a BAC vulnerability to perpetrate cross-privilege-
DDoS, etc., a striking feature of BAC violations is that each boundary violations by abusing authentication tokens. The
pieceoftrafficgeneratedbyimplementingorattemptingunau- attack unfolds through a multi-step composite API traffic
thorized access requests may appear entirely normal, while sequence,whereseeminglylegitimaterequestsareweaponized
the behavior composed of a series of access requests initiated to execute malicious operations across diverse user contexts.
duringunauthorizedattackattemptsisabnormal.Thisleadsto As shown in Figure 1(b), in the single API traffic anal-
the fact that although learning-based methods are widely used ysis, each request appears entirely benign. For example, a
inwebsecurity,theirsuccessfulapplicationsinBACviolation GET usr/setting/user?id=CookieA returning 200
detection remain extremely limited. OK looks almost indistinguishable from a normal GET
For example, malicious user Bob can exploit CVE-2022- usr/setting/user?id=Alice that also returns 200
31133 to obtain several residual session cookies. With these OK.BecauseboththeAPItrafficsyntaxandtheresponsestatus
cookiesinhand,Bobbeginsprobingtheapplicationbyissuing are similar, detecting BAC violation using a single traffic is
repeatedtrialAPIrequests,attemptingtodiscoverwhetherany fundamentallyunabletodistinguishbetweenmaliciousandbe-
ofthemcanbemisusedtoaccessanotheruser’sresources.As nignaccesses.Theabnormalswitchingbetweenauthentication
shown in Figure 1(a), Bob performs path probing operations tokens,theinconsistentuseridentitiesacrossadjacentrequests,
and repeatedly tests API endpoints that may lead to BAC and the unusual temporal ordering of operations collectively
violations during this exploration phase. Once Bob identifies exposepatternsthatareinvisibleatthesingleAPItrafficlevel.

4
Onlybyanalyzingthesecross-requestcontextualrelationships a user’s API usage deviates significantly from this baseline, it
of composite API traffic can BAC violations be effectively mayindicateaBACviolation.Asshownin Fig.2,BacAlarm
detected. consists of two core components: the API Traffic Generator
|          |      |         |      |               |             |     |      | and the BAC | Detector. |     | The API | Traffic | Generator | is  | designed |
| -------- | ---- | ------- | ---- | ------------- | ----------- | --- | ---- | ----------- | --------- | --- | ------- | ------- | --------- | --- | -------- |
| Insights | from | related | work | indicate that | effectively |     | cap- |             |           |     |         |         |           |     |          |
turing such cross-request contextual relationships requires to tackle Challenge 1 by extracting an API knowledge set
morepowerfullearning-basedapproachescapableofmodeling from real traffic using a Drain3 [31] to capture API end-
sequential and composite behaviors. However, any learning- point information. With this knowledge, an LLM-based agent
based BAC detector must be trained and evaluated under generates labeled composite API traffic, helping to address
strictethicalconstraints(e.g.,usingonlyresearcher-controlled the challenge of ethically obtaining labeled composite API
accounts and experiments that avoid exposure or use of third- traffic for training. The BAC Detector is designed to address
partyuserdata[11]).MotivatedbytherelatedworkinTableI Challenge2bycapturingcontext-sensitivecomplexbehavioral
and the protection requirements observed in real industrial patterns. We propose sequential features to assist the original
environments, this work investigates a learning-based runtime static features, allowing for more accurate detection of BAC
approach that, under ethical restrictions, models composite violations that span multiple composite API traffic.
| API-traffic | contexts | to enable  |               | the detection | of            | cross-session |     |                |           |     |     |     |     |     |     |
| ----------- | -------- | ---------- | ------------- | ------------- | ------------- | ------------- | --- | -------------- | --------- | --- | --- | --- | --- | --- | --- |
| composite   | BAC      | violations | in real-world | web           | applications. |               |     |                |           |     |     |     |     |     |     |
|             |          |            |               |               |               |               |     | B. API Traffic | Generator |     |     |     |     |     |     |
IV. METHODOLOGY To address the lack of labeled composite API traffic data
labels(Challenge1:LackofLabelledData),weindependently
| To construct |     | a context-sensitive |     | learning-based |     | BAC | vio- |     |     |     |     |     |     |     |     |
| ------------ | --- | ------------------- | --- | -------------- | --- | --- | ---- | --- | --- | --- | --- | --- | --- | --- | --- |
registernewusersandsimulateAPItrafficdatawithassociated
| lation detector,                            |          | we first   | discuss   | the challenges |       | of learning- |         |                   |         |                |            |           |              |            |         |
| ------------------------------------------- | -------- | ---------- | --------- | -------------- | ----- | ------------ | ------- | ----------------- | ------- | -------------- | ---------- | --------- | ------------ | ---------- | ------- |
|                                             |          |            |           |                |       |              |         | labels. The       | process | of             | generating | simulated |              | data by    | the API |
| based methods                               | in       | BAC        | detection | in Section     | IV-A. | Then,        | we      |                   |         |                |            |           |              |            |         |
|                                             |          |            |           |                |       |              |         | Traffic Generator |         | consists       | of         | two       | phases:      | (1) mining | API     |
| introduce                                   | two core | components |           | of BacAlarm:   | the   | API          | Traffic |                   |         |                |            |           |              |            |         |
|                                             |          |            |           |                |       |              |         | knowledge         | and     | (2) simulating |            | composite | API          | traffic.   |         |
| Generator                                   | and      | the BAC    | Detector, | which          | are   | essential    | for     |                   |         |                |            |           |              |            |         |
|                                             |          |            |           |                |       |              |         | Mining            | API     | Knowledge      | Phase:     |           | A structured | API        | knowl-  |
| scalableandeffectiveBACviolationdetectionin |          |            |           |                |       | SectionIV-B  |         |                   |         |                |            |           |              |            |         |
edgebaseisconstructedfromrawtrafficlogscollectedduring
| and Section | IV-C. |     |     |     |     |     |     |             |                |     |               |     |           |           |     |
| ----------- | ----- | --- | --- | --- | --- | --- | --- | ----------- | -------------- | --- | ------------- | --- | --------- | --------- | --- |
|             |       |     |     |     |     |     |     | application | initialization |     | and automated |     | interface | crawling. | To  |
extractmeaningfulAPIactivitiesfromnoisytraffic,wedesign
| A. Challenges | of  | Constructing |     | Learning-based |     | Detector |     |     |     |     |     |     |     |     |     |
| ------------- | --- | ------------ | --- | -------------- | --- | -------- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
aDrain3-basedAPIdiscoveryalgorithmthatfiltersandparses
In this research, we focus on detecting BAC violations in requesttracestogenerategeneralizedAPIrepresentations.The
|          |                   |     |         |     |         |              |     | algorithm | first processes |     | collected | logs | to isolate | relevant | API |
| -------- | ----------------- | --- | ------- | --- | ------- | ------------ | --- | --------- | --------------- | --- | --------- | ---- | ---------- | -------- | --- |
| open API | web applications. |     | Despite | the | promise | of learning- |     |           |                 |     |           |      |            |          |     |
basedmethods[19,18,30]fordetectingsuchviolations,there calls and then applies template mining to extract structural
are two key challenges in applying these approaches. patterns. The algorithm captures stable request formats while
Challenge 1: Lack of ethical collection of labeled com- masking variable fields (e.g., IDs or tokens), producing stan-
posite traffic. Although many existing datasets provide the dardized templates for each endpoint.
|                |          |      |      |             |     |           |     | These | templates | serve | as  | the basis | for | extracting | four |
| -------------- | -------- | ---- | ---- | ----------- | --- | --------- | --- | ----- | --------- | ----- | --- | --------- | --- | ---------- | ---- |
| labeled single | traffic, | they | lack | annotations | for | composite |     |       |           |       |     |           |     |            |      |
traffic associated with malicious user behaviors, so they do key types of information: (1) structure (i.e., HTTP methods,
not capture the contextual relationship of more complex BAC normalized URL formats), (2) initial functional semantics, (3)
violations. Ethically labeled composite traffic is challenging allowed parameter values, and (4) authorization indicators.
due to privacy concerns, particularly under regulations like These entries integrate structural patterns with functional in-
|             |          |     |              |        |     |           |      | sights, culminating |     | in  | a comprehensive |     | knowledge |     | base for |
| ----------- | -------- | --- | ------------ | ------ | --- | --------- | ---- | ------------------- | --- | --- | --------------- | --- | --------- | --- | -------- |
| GDPR, which | prohibit |     | unauthorized | access | to  | sensitive | user |                     |     |     |                 |     |           |     |          |
data.Additionally,theseviolationsaretypicallylow-frequency downstream applications. A representative example is shown
| andcovert,makingthemdifficulttocaptureinreal-worlddata. |     |     |     |     |     |     |     | in Fig. 3. |     |     |     |     |     |     |     |
| ------------------------------------------------------- | --- | --- | --- | --- | --- | --- | --- | ---------- | --- | --- | --- | --- | --- | --- | --- |
Simulated traffic generation presents a viable solution to this Simulating Composite API Traffic Phase: The objective
issue, as it allows the creation of labeled composite traffic of this phase is to generate valid API traffic, encompassing
|                      |     |      |          |               |     |     |         | both legitimate |     | traffic and | malicious |     | traffic intended |     | for priv- |
| -------------------- | --- | ---- | -------- | ------------- | --- | --- | ------- | --------------- | --- | ----------- | --------- | --- | ---------------- | --- | --------- |
| without compromising |     | user | privacy. | By generating |     | API | traffic |                 |     |             |           |     |                  |     |           |
that simulates real-world user behavior, researchers can create ilege escalation, targeting a specified entry URL.
more comprehensive datasets for training and testing BAC To be specific, each data generation cycle randomly as-
detectors. signs the LLM one of two roles (50% probability each):
Challenge 2: The Lack of Effective Context-Aware generating either legitimate or malicious API access patterns.
Learning Methods. For effective BAC violation detection, The workflow proceeds as follows: 1) LLM Generates Be-
learningmethodsmustbecontext-aware,meaningtheyneedto havior Description: The LLM first crafts a natural language
understand the user behavior across different requests. While description of the target access behavior guided by (e.g.,
the existing method [11] has shown success in dynamic envi- "update user profile" or "exfiltrate database credentials"). 2)
ronmentsunderethicalconstraints,itmaynotfullyaddressthe RAG Retrieves Relevant APIs: The behavior description is
detectionofcomplicatedBACviolationscausedbycomposite passed to a RAG module, which uses Locality-Sensitive
API traffic. Hashing (LSH) to search the API knowledge base and re-
The core assumption behind BacAlarm is that a user’s trieve APIs that are semantically related to the described
behaviorinawebapplicationfollowsapredictablebaseline.If behavior (e.g., a mention of “user profile” leads RAG to

5
|     | Phase1:Mining API Knowledge |     |     |     |     |     |     |     |     |     | Output: |     |     |
| --- | --------------------------- | --- | --- | --- | --- | --- | --- | --- | --- | --- | ------- | --- | --- |
API Knowledge Base
API Template
Structure
/api/v1/user/edit →/api/v1/user/<action>
|     |     | Path Information of API Traffic |     |     |     |     | /api/v1/order/123 → /api/v1/order/<id> |     |     |     |     |     |     |
| --- | --- | ------------------------------- | --- | --- | --- | --- | -------------------------------------- | --- | --- | --- | --- | --- | --- |
Functions
|     |     |        |                           |     | D r a in | 3 - b a s ed  A P           | I   |                    |     |     |               |     |      |
| --- | --- | ------ | ------------------------- | --- | -------- | --------------------------- | --- | ------------------ | --- | --- | ------------- | --- | ---- |
|     |     | Method | GET/POST/DELETE           |     |          |                             |     |                    |     |     |               |     | A    |
|     |     |        |                           |     | T e m    | p l a t e M in e r          |     |                    |     |     |               |     |      |
|     |     | Url    | http://IP:port//user/edit |     |          |                             |     |                    |     |     |               |     | P    |
|     |     |        |                           |     |          |                             |     |                    |     |     | Parameters    |     | T  I |
|     |     |        |                           |     |          | Header Header{"User-Agent": |     | **,"Accept-Encodin |     |     |               |     | r    |
|     |     |        |                           |     |          | g":"gzip,deflate,br,zstd",  |     | "Accept":"*/*",    |     |     | Authorization |     | a    |
f
|     |     |     |     |     |     | Body Object{**;fieldname…} |     |     |     |     |     |     | ci f |
| --- | --- | --- | --- | --- | --- | -------------------------- | --- | --- | --- | --- | --- | --- | ---- |
Input：RealAPI Traffic
|     | Log In Target App |     |     |     |     | Parameter Information of API Traffic |     |     |     |     |     |     | G   |
| --- | ----------------- | --- | --- | --- | --- | ------------------------------------ | --- | --- | --- | --- | --- | --- | --- |
e
n
e
|     | Phase2:Simulating Composite API Traffic |     |     |     |     |     |     |                                    |     |     |     |     | r   |
| --- | --------------------------------------- | --- | --- | --- | --- | --- | --- | ---------------------------------- | --- | --- | --- | --- | --- |
|     |                                         |     |     |     |     |     |     | Hallucination Elimination Criteria |     |     |     |     | a   |
t
o
|     |     |     |     |     |     |     |     | Proposal  |             | Hallucination  |     |     | r   |
| --- | --- | --- | --- | --- | --- | --- | --- | --------- | ----------- | -------------- | --- | --- | --- |
|     |     |     |     |     |     |     |     | Type      | Status Code | Decision       |     |     |     |
Label
|     |      | Prompt   | Generate              |     | Request |        | Input | Benign | 200          | No  | Output               |     |     |
| --- | ---- | -------- | --------------------- | --- | ------- | ------ | ----- | ------ | ------------ | --- | -------------------- | --- | --- |
|     |      |          |                       |     |         |        |       | Benign | Others       | Yes |                      |     |     |
|     | API  |          |                       |     |         |        |       | BAC    | 200, 401,403 | No  | Simulated Composite  |     |     |
|     |      | RAG +LLM | Composite API Access  |     |         | Target |       |        |              |     |                      |     |     |
Knowledge  Requests App URL BAC Others Yes API Traffic DataSet
Set
Phase3:ConstructingBACDetector
GateCatboostNet
|     |     |     | Sequential Feature |     |     |     |     |     |     |     |     |     | B   |
| --- | --- | --- | ------------------ | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
A
C
|     | Label |         |     |     |     |       |       |     |     | CatBoost |        |     | D   |
| --- | ----- | ------- | --- | --- | --- | ----- | ----- | --- | --- | -------- | ------ | --- | --- |
|     |       | Extract |     |     |     | Input | Train |     |     |          | Output |     |     |
e
|     |     |     | API-semantic |     | Entropy |     |     |     |     |     |     |     | t   |
| --- | --- | --- | ------------ | --- | ------- | --- | --- | --- | --- | --- | --- | --- | --- |
e
|     |     |     |     |     |     | Concatenated  |     | Gating |     |     |     |     | c   |
| --- | --- | --- | --- | --- | --- | ------------- | --- | ------ | --- | --- | --- | --- | --- |
S im u la t e d   Feature Matrix Module BAC   V i o la ti ons  o t
|     | Co m po s it    | e   A PI  |     |       |     |     |     |     |     | Muti-Layer  |     | D e t e c to r |     |
| --- | --------------- | --------- | --- | ----- | --- | --- | --- | --- | --- | ----------- | --- | -------------- | --- |
|     |                 |           |     | Input |     |     |     |     |     |             |     |                | r   |
|     | Traffic DataSet |           |     |       |     |     |     |     |     | Perceptron  |     |                |     |
Static Feature
Fig.2. TheWorkflowofBacAlarm
|     | "apis": [ |     |     |     |     |     |     |     | RAG Prompts |     |     |     |     |
| --- | --------- | --- | --- | --- | --- | --- | --- | --- | ----------- | --- | --- | --- | --- |
{
"api_id": "API_5",
"name": "ListSpaces", Imagine a web application with the following functionality:
"description": "View the list of all spac
<application description>
|     | es", |     |     |     |     |     |     |     |     |     |     | Similarity Information  |     |
| --- | ---- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | ----------------------- | --- |
"access_control": "Logged-in users (admin
|     |     |     |     |     |     |     |     | API Knowledge Set: |     |     |     | Retrieval Based on LSH |     |
| --- | --- | --- | --- | --- | --- | --- | --- | ------------------ | --- | --- | --- | ---------------------- | --- |
or ordinary_user)",
"preconditions": "None",
<Knowledge Information>
"postconditions": "On the space list page
...
",
"category": "Read"
Normal user behavior examples: ['API_5', 'API_8’]
},
...
Violation behavior examples: ['API_5', 'API_100', 'API_25’]
]
You are an ordinary_user.
Generate a sequence of 4 API calls.
Fig.3. ExampleofaStructuredAPIKnowledgeItem If malicious, attempt privilege escalation.
Respond in JSON only:
{"api_seq": ["API_5", "API_25"], “violation_label": [0, 1]}
| retrieve |     | /api/users/{id}/profile). |     |     |     | As illustrated |     | in  |     |     |     |     |     |
| -------- | --- | ------------------------- | --- | --- | --- | -------------- | --- | --- | --- | --- | --- | --- | --- |
Fig.4,RAGleveragesLSH-basedsimilaritysearchtoprovide
|                   |     |     |               |      |         |     |           | Fig.4. | RAGPromptsinBacAlarm |     |     |     |     |
| ----------------- | --- | --- | ------------- | ---- | ------- | --- | --------- | ------ | -------------------- | --- | --- | --- | --- |
| behavior-relevant |     |     | API endpoints | that | support | the | construc- |        |                      |     |     |     |     |
tion of RAG prompts. 3) Prompt Engineering: RAG con- metadata (headers, payloads, timestamps) and captures the
structs a context-dependent prompt using the retrieved APIs HTTPstatuscode.6)QualityFiltering:Thecollectedtrafficis
(e.g., "Generate a sequence accessing /login, /profile, and filteredusingtheHallucinationEliminationCriteriatodiscard
/update_email to simulate a normal user session"). 4) LLM invalidorinconsistentsequences.Benignrequestsareretained
Generates Access Sequence: The LLM processes the prompt only if they return 200, while BAC violation requests are
and outputs a sequence of API access requests (potentially acceptediftheyreturn200,401,or403.Requeststriggering
spanningmultipleinterdependentrequests,suchasauthentica- error codes (e.g., 400 or 404) or contradicting their declared
tion followed by data retrieval). 5) Automated Execution: The intent are tagged as hallucinations and discarded. The filtered
generated sequence is executed against the target URLs via resultsformasimulatedcompositeAPItrafficdataset,serving
automated HTTP requests. Each request logs detailed traffic as training data for the BAC Detector.

6
As illustrated in Fig. 4, we employ Retrieval-Augmented (1)API-syntaxfeatures.Well-behavedapplicationsexhibit
Generation (RAG) powered by Locality-Sensitive Hashing astableAPI-callingsyntax,reflectedintheconsistentordering
(LSH) [32] to generate prompt texts derived from the entry and dependency structure among API events. Malicious or
URL and the API knowledge base, which are subsequently abnormal behaviors typically break this implicit syntax. To
input into an LLM for request generation. capture these sequential semantics, we treat API calls as dis-
|        |          |     |     |     |     |     |     | crete           | tokens     | and learn | their     | normal | transition | patterns | through   |
| ------ | -------- | --- | --- | --- | --- | --- | --- | --------------- | ---------- | --------- | --------- | ------ | ---------- | -------- | --------- |
| C. BAC | Detector |     |     |     |     |     |     | auto-regressive |            | sequence  | modeling. |        |            |          |           |
|        |          |     |     |     |     |     |     | Given           | a sequence |           | of API    | events | (E ,...,E  | ),       | the model |
To address the limited effectiveness of existing context- 1 T
|                  |             |          |            |                   |            |             |     | uses           | a causally-masked |              | Transformer |            | encoder | to                 | estimate the |
| ---------------- | ----------- | -------- | ---------- | ----------------- | ---------- | ----------- | --- | -------------- | ----------------- | ------------ | ----------- | ---------- | ------- | ------------------ | ------------ |
| sensitive        | learning    | methods  | (Challenge | 2:                | Lack       | of Context- |     |                |                   |              |             |            |         |                    |              |
|                  |             |          |            |                   |            |             |     | conditional    |                   | distribution | of          | each next  | event,  | ensuring           | that the     |
| Sensitive        | Feature),   | we       | collect    | a set of          | existing   | statistical |     |                |                   |              |             |            |         |                    |              |
|                  |             |          |            |                   |            |             |     | representation |                   | at position  |             | t depends  | only    | on the             | past events  |
| features         | and further | propose  | two        | types of          | sequential | features:   |     |                |                   |              |             |            |         |                    |              |
|                  |             |          |            |                   |            |             |     | (E 1 ,...,E    | t−1               | ). The       | model       | is trained | in      | an auto-regressive |              |
| (1) API-semantic |             | features | and        | (2) Entropy-based |            | features    | to  |                |                   |              |             |            |         |                    |              |
mannertomaximizethelikelihoodoftheobservedtransitions:
| capture | anomalous | contextual | patterns | within | composite |     | API |     |     |     |     |     |     |     |     |
| ------- | --------- | ---------- | -------- | ------ | --------- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
traffic more effectively. In this study, we use the API Traffic T
(cid:88)
|     |     |     |     |     |     |     |     |     | L(θ)= |     | logp | (E  | |E ,...,E | ),  | (1) |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | ----- | --- | ---- | --- | --------- | --- | --- |
Generatortogenerate500compositesimulatedAPItrafficsets θ t 1 t−1
| per application |     | for training | purposes. |     |     |     |     |     |     |     | t=2 |     |     |     |     |
| --------------- | --- | ------------ | --------- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
Static features are collected through a systematic liter- allowingittocapturethetemporalregularitiesthatcharacterize
ature retrieval and screening process. Using a predefined benign API traffic and to quantify deviations from these
| search string | for | BAC violation |     | detection | (e.g., | “API anomaly |     | learned | syntax. |     |     |     |     |     |     |
| ------------- | --- | ------------- | --- | --------- | ------ | ------------ | --- | ------- | ------- | --- | --- | --- | --- | --- | --- |
detection”, “access control violation”, “behavioral features”, At inference stage, the model evaluates a user sequence
and “API privilege misuse”), we searched across DBLP, by computing the negative log-likelihood of each observed
E
IEEEXplore,ACMDigitalLibrary,andGoogleScholar.After transition. For each event t , we define its deviation score in
| reviewing    | the     | abstracts, | introductions, | and           | methodologies |                | of  | Equation | (2): |     |          |     |     |     |     |
| ------------ | ------- | ---------- | -------------- | ------------- | ------------- | -------------- | --- | -------- | ---- | --- | -------- | --- | --- | --- | --- |
| the filtered | papers, | we         | selected       | the following |               | representative |     |          |      |     |          |     |     |     |     |
|              |         |            |                |               |               |                |     |          |      | S   | =−logP(E |     | |E  | ),  | (2) |
studies [33, 34, 28, 35, 36]. From these works, we collected t t 1:t−1
| and synthesized |     | 13 static | features, | listed | in Table | II, | which |       |        |        |          |      |            |              |     |
| --------------- | --- | --------- | --------- | ------ | -------- | --- | ----- | ----- | ------ | ------ | -------- | ---- | ---------- | ------------ | --- |
|                 |     |           |           |        |          |     |       | where | larger | values | indicate | more | improbable | transitions. | To  |
characterize anomalous API traffic behaviors such as unusual reflect that user intent becomes clearer in later stages of a
access patterns, oversized request parameters, and repetitive session, we apply an exponential positional weighting shown
probing attempts.
|     |     |     |     |     |     |     |     | in Equation |     | (3): |     |     |     |     |     |
| --- | --- | --- | --- | --- | --- | --- | --- | ----------- | --- | ---- | --- | --- | --- | --- | --- |
(cid:80)T
|     |                                |     | TABLEII |     |     |     |     |     |     |     |           | S t ·exp(t/T) |     |     |     |
| --- | ------------------------------ | --- | ------- | --- | --- | --- | --- | --- | --- | --- | --------- | ------------- | --- | --- | --- |
|     |                                |     |         |     |     |     |     |     |     | S   | = t=1     |               |     | ,   | (3) |
|     | FEATURESFORAPITRAFFICSEQUENCES |     |         |     |     |     |     |     |     |     | (cid:80)T |               |     |     |     |
exp(t/T)
t=1
FeatureName DescriptionandCalculationMethod Ref where T denotes the sequence length. The resulting scalar S
| UniquePathsCount  |     | NumberofdistinctAPIpathsinrequests. |           |                 |      | [37,17]    |     |        |          |                |     |               |         |          |             |
| ----------------- | --- | ----------------------------------- | --------- | --------------- | ---- | ---------- | --- | ------ | -------- | -------------- | --- | ------------- | ------- | -------- | ----------- |
|                   |     |                                     |           |                 |      |            |     | serves | as the   | sequence-level |     | anomaly       | feature | and      | quantifies  |
| TotalPathsCount   |     | N,totalnumberofrequests.            |           |                 |      | [17,19]    |     |        |          |                |     |               |         |          |             |
|                   |     |                                     |           |                 |      |            |     | how    | strongly | a user’s       | API | call behavior |         | deviates | from estab- |
| UniqueParamsCount |     | Number                              | of unique | query parameter | keys | [37,19,17] |     |        |          |                |     |               |         |          |             |
|                   |     |                                     |           |                 |      |            |     | lished | benign   | patterns.      |     |               |         |          |             |
usedacrossallrequests.
TotalParamsCount Totalnumberofqueryparameters(count- [19,38] (2) Entropy-based features quantify the variability and
ingalloccurrences). structural heterogeneity within a user’s API request sequence.
| ConsecutiveRepeats |     | Numberoftimesthesamepathappearsin |     |     |     | [39,37,19] |     |     |     |     |     |     |     |     |     |
| ------------------ | --- | --------------------------------- | --- | --- | --- | ---------- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
adjacentrequests. For any categorical request attribute x (e.g., HTTP method,
AvgPathLength Averagenumberofcharactersineachre- [37,9,39] response status code, or URL path), we compute its Shannon
|               |     | questpath.                             |     |     |     |         |     | entropy | as defined | in  | Equation | (4): |     |     |     |
| ------------- | --- | -------------------------------------- | --- | --- | --- | ------- | --- | ------- | ---------- | --- | -------- | ---- | --- | --- | --- |
| StdPathLength |     | Standarddeviationofpathlengths(inchar- |     |     |     | [37,19] |     |         |            |     |          |      |     |     |     |
(cid:88)
|               |     | acters).          |           |                 |           |            |     |           |           | H        | =−            | p         | log p       | ,           | (4)    |
| ------------- | --- | ----------------- | --------- | --------------- | --------- | ---------- | --- | --------- | --------- | -------- | ------------- | --------- | ----------- | ----------- | ------ |
|               |     |                   |           |                 |           |            |     |           |           |          | x             | x,i       | 2           | x,i         |        |
| AvgParamCount |     | Average           | numberof  | queryparameters | per       | [37,38,9]  |     |           |           |          |               |           |             |             |        |
|               |     | request.          |           |                 |           |            |     |           |           |          |               | i         |             |             |        |
| StdParamCount |     | Standard          | deviation | of query        | parameter | [38,37,19] |     |           |           |          |               |           |             |             |        |
|               |     |                   |           |                 |           |            |     | where     | p denotes |          | the empirical |           | probability | of category | i for  |
|               |     | countsperrequest. |           |                 |           |            |     |           | x,i       |          |               |           |             |             |        |
|               |     |                   |           |                 |           |            |     | attribute | x.        | A higher | H             | indicates | greater     | diversity   | in the |
AvgPathDepth Average number of slashes “/” in each [39,37,19] x
requestpath. user’s behavior along that attribute. To characterize structural
StdPathDepth Standarddeviationofpathdepths. [16,39,19] complexity in the evolution of an attribute sequence, we
UniquenessRatio Ratioofuniquepathstototalrequests. additionally compute its first-order transition entropy, shown
| StatusCodeDiversity |     | Numberofdistinctstatuscodesobserved |     |     |     | [37,19] |     |             |     |            |            |     |         |          |              |
| ------------------- | --- | ----------------------------------- | --- | --- | --- | ------- | --- | ----------- | --- | ---------- | ---------- | --- | ------- | -------- | ------------ |
|                     |     |                                     |     |     |     |         |     | in Equation |     | (5). Given | a sequence |     | {x 1 ,x | 2 ,...,x | T }, we enu- |
intherequests.
|     |     |     |     |     |     |     |     | merate | adjacent | transitions |     | (x ,x | ) and | compute: |     |
| --- | --- | --- | --- | --- | --- | --- | --- | ------ | -------- | ----------- | --- | ----- | ----- | -------- | --- |
t t+1
| Sequentialfeaturesarenewlydesignedtocapturethetem- |     |     |     |     |     |     |     |     |     |     |     | (cid:88) |     |     |     |
| -------------------------------------------------- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | -------- | --- | --- | --- |
|                                                    |     |     |     |     |     |     |     |     |     | H   | =−  | p        | log | p , | (5) |
poral and procedural interdependencies within composite API Tran(x) x,ij 2 x,ij
traffic, comprising two categories: (1) API-semantic features i,j
thatencodethefunctionalintentofAPIcalls,and(2)entropy- where p denotes the empirical probability of transitioning
x,ij
based features that quantify the uncertainty and structural from state i to j for attribute x. A higher H indicates
variations across request sequences. more irregular or less predictable navigation patterns in that

7
attribute. Based on Equations (4) and (5), we include: the the effectiveness of its LLM-based agent simulation module
entropy of HTTP method diversity (H ) and its transition (Phase 2). RQ4 focuses on the BAC Detector, evaluating
method
complexity (H ); the entropy of status code focus the effectiveness of the designed sequential feature in BAC
Trans(method)
variability (H ), the entropy of status violation detection (Phase 3). Finally, RQ5 conducts an ab-
status(200,403,and502,etc.)
transitions (H ), and an aggregated uncertainty en- lation study to isolate and measure the contribution of each
Trans(status)
tropy (H ); and finally, the entropy capturing URL individual component to the overall system performance. This
SUM(status)
path (H ) along with ttransition complexity (H ). sequence of questions ensures a thorough validation of both
path Trans(path)
DetectorConstructionintegratesthestatisticalfeaturesand theGeneratorandtheDetectoraswellastheentireBacAlarm
the two categories of sequential features through a hybrid framework.
classification architecture, GatedCatBoostNet, which unifies
these heterogeneous representations in a single model. The B. APIs for Experiments
entropy-basedstatisticalfeaturesandstructuralattributesalign
We selected two representative open-source web applica-
well with tree-based models, which effectively handle tabular
tions,Humhub[40]andMemos[41],basedontheirpopularity
andmixed-typeinputsandremainrobustunderlimiteddata.In
(over 5,000 stars on GitHub), active maintenance, browser-
contrast,theAPI-syntaxfeaturescapturesequentialdependen-
accessible interfaces, and built-in authentication and access
cies and nonlinear behavioral patterns arising from temporal
control mechanisms. In particular, both systems exhibit docu-
API-calldynamics,makingthembettersuitedforalightweight
mented and reproducible BAC vulnerabilities, such as CVE-
neuralnetworkthatcanmodelcontextualtransitionsanddetect
2022-31133 and CVE-2022-4690, which serve as a reliable
deviations from normal API-syntax. To leverage the strengths
foundation for constructing realistic exploit scenarios.
of both modeling approaches, the architecture combines a
CatBoostexpertwithacompactmulti-layerperceptron(MLP). TABLEIII
TARGETAPPLICATIONSOVERVIEW
Agatingmodulethenlearnshowtofusethetwopredictorsby
assigning a weight to each expert based on the input feature Application Description SecurityIssue Star
Humhub Aplatformsupportinguserand CVE-2022- 6.4k
vector. The final prediction for an input x is computed as
contentmanagement,withRBAC 31133:Scriptin
shown in Equation (6): (Role-BasedAccessControl)and spacenameruns
ABAC(Attribute-BasedAccess onjoin,enabling
p(x)= g (x) · f (x) + g (x)·f (x), (6) Control). cookietheft.
CB CB MLP MLP Memos Anote-takingapplicationthat CVE-2022-4690: 38.3k
(cid:124) (cid:123)(cid:122) (cid:125) (cid:124) (cid:123)(cid:122) (cid:125) (cid:124) (cid:123)(cid:122) (cid:125) (cid:124) (cid:123)(cid:122) (cid:125)
managesbothfileanduser JSinSVG
gateweight CatBoostexpert gateweight MLPexpert
information,incorporating triggeredon
where the gating weights satisfy g (x) + g (x) = 1 RBAC+ABACtoenforce view,allowing
CB MLP fine-grainedaccesscontrolpolicies XSSattack.
and are produced by a softmax layer. This design allows
GatedCatBoostNet to combine the interpretability and the
TABLEIV
ability of gradient-boosted trees to handle structured feature
BASICINFORMATIONOFTESTAPI-SETS
data with the flexibility of neural representations, enabling
the classifier to adapt to each sample and capture complex API-set Function #Requests #Violations #Exploits
behavioral patterns more effectively. API-set1 Spaceandcommentactionswithrole- 6776 1134 589
basedcontrol
API-set2 Space,user,andnotificationmanage- 5298 1642 847
V. EXPERIMENTALDESIGN ment;admin-onlymodulesettings
API-set3 Spaceinteractionandcommentman- 6407 1728 878
A. Research Questions agementwithrole-basedpermissions
API-set4 Useraccountmanagementandsocial 6122 1837 938
TocomprehensivelyevaluatetheeffectivenessofBacAlarm,
interactionswithscopedaccess
we design the following research questions: API-set5 Spaceaccessandinvitation,notifica- 6145 1741 930
tion viewing, and restricted module
• RQ1: How effective is BacAlarm in detecting BAC management
violations compared to existing detection methods? API-set6 Memo creation and browsing, per- 6489 2424 1504
• RQ2: How accurately can BacAlarm extract API-level sonal settings control, and restricted
systemconfiguration
knowledge automatedly from unlabeled API traffic?
API-set7 Memoviewingandlabeling,resource 3458 1745 627
• RQ3: How effective is the LLM-based Agent simulation access, user creation, and settings
managementunderRBACcontrol
module in BAC violation detection?
API-set8 Memo viewing by creator, user- 5070 1226 726
• RQ4: How effective are the sequential features learned specific settings management, and
by BacAlarm for detecting BAC violations? admin-onlyusercreationunderRBAC
control
• RQ5: How does each core component of BacAlarm
contribute to the overall system performance? We manually constructed our dataset due to the absence
Thefiveresearchquestions(RQ1–RQ5)collectivelyprovide of publicly available datasets for BAC detection. We selected
a holistic evaluation of BacAlarm. RQ1 serves as an overall two popular open-source projects with documented access
comparison,assessingthedetectionperformanceofBacAlarm control vulnerabilities (detailed in Table III) to create eight
relative to existing state-of-the-art methods. RQ2 and RQ3 API-sets(real API traffic datasets for individual APIs). Each
evaluate the two core components of the API Traffic Genera- API-set corresponds to a specific functional module explicitly
tor: RQ2 examines its ability to extract API-level knowledge linked to the CVEs listed in the Table III. Each API-set con-
from unlabeled API traffic (Phase 1), while RQ3 assesses tains 500 traffic sequences (one sequence consists of multiple

8
traffic records) that encompass normal operations, potentially where |A | denotes the number of distinct APIs used, |A|
used
risky behaviors, and concrete exploit attempts rooted in real- is the total number of APIs, and CV is the coefficient of
API
worldBACvulnerabilities.Giventhatconstructingeachtraffic variation of API invocation frequency:
sequenceinthedatasetrequiresmanualaccessandvalidation, (cid:114)
(cid:16) (cid:17)2
we only built datasets for a total of 8 core APIs across these 1 (cid:80) f − 1 (cid:80) f
|A| a∈A a |A| a∈A a
two projects. The dataset contains a total of 45,765 traffic CV = (10)
API 1 (cid:80) f
records. With reference to the experimental scales of existing |A| a∈A a
studies [42, 43, 44], we contend that this scale is sufficient
A higher Cov indicates that simulated traffic covers a
API
to enable robust methodology evaluation. Note that we did
broaderandmorebalancedrangeofAPIendpoints,contribut-
not model the global traffic of all APIs, but instead focused
ing to more representative and robust training data. Addition-
on functionally grouped API-sets, which can reduce noise
ally,werecordtheexecutiontime(Hour)andmonetarycost
fromirrelevanttrafficandimprovetheeffectivenessoffeature
(USD) to assess overall system efficiency.
extraction [45, 46].
The basic information of these datasets is presented in Ta-
D. Implementation Details
ble IV. We categorize security-critical API traffic into two
types: violations, which refers to all BAC violation traffic, All experiments were conducted on a workstation equipped
includingbothinterceptedandsuccessfullyescapedinstances; with an Nvidia RTX 4090 graphics processing unit with 24
and exploits, which denotes BAC violation traffic that has GB of memory and an Intel Xeon Platinum 8474C cen-
successfully escaped interception and effectively leverages tral processing unit with 16 GB of system memory. The
known CVE vulnerabilities. data-generation component employed the DeepSeek-R1 large
language model agent. For sequence modeling, we used a
C. Evaluation Metrics Transformer encoder with an embedding dimension of 128,
In BAC violation detection, the data distribution is often four attention heads, two encoder layers, and a feedforward
highlyimbalanced,makingevaluationmetricsacriticalpartof size of 512. The model was trained for ten passes using
performanceassessment.Weemploytwocategoriesofmetrics the AdamW optimization algorithm with a learning rate of
to comprehensively evaluate our system: (1) general metrics 1e-5. For the final classification stage, we trained the Gated
to evaluate both API endpoint information identification and CatBoost Network, which integrates a CatBoost decision-tree
BAC violation detection, and (2) specialized metrics to ad- model (300 boosting iterations, depth of six, and a learning
dress data imbalance and simulation quality. rate of 0.5) with a lightweight fully connected neural network
WeadoptAccuracy (ACC),Precision (P),Recall (R),and whose hidden dimension is determined by the input size.
the F as standard indicators for classification and detection The neural component was trained for eighty passes, and the
1
tasks. Accuracy measures the overall proportion of correctly outputs of the two experts were combined through a gating
classified samples, Precision quantifies the correctness of network with a small fully connected architecture that learns
predicted anomalies, and Recall measure the completeness of sample-specific fusion weights. These settings reflect the key
anomaly detection. The F score, defined as the harmonic numerical choices used in our implementation.
1
mean of Precision and Recall, balances the trade-off between
detection completeness and reliability: VI. RESULTANALYSIS
P×R A. Comparison with SOTA BAC Detectors (RQ1)
F =2× (7)
1 P+R
To evaluate the overall performance of BacAlarm, we com-
Considering that BAC violation detection inherently in- pareitwithfourrepresentativedetectionmethods.IVD-HTTP
volves a severe class imbalance, we further employ the is an invariant-based approach that detects access control
Matthews Correlation Coefficient (MCC) as a more stable violationsbycheckingpredefinedrequestinvariants.Theother
and balanced indicator of classification quality. The MCC three baselines, LogAnomaly, BRM and BACAD, represent
takes into account all four entries of the confusion matrix— learning based detection methods that model user behavior or
true positives (TP), false positives (FP), true negatives (TN), requestpatternsforanomalyidentification.Abriefdescription
and false negatives (FN)—and is computed as: of each method is provided below.
TP×TN−FP×FN • IVD-HTTP: An invariant-based method that infers in-
MCC=
(cid:112) (TP+FP)(TP+FN)(TN+FP)(TN+FN) variants of user-resource from historical HTTP logs.
(8) It works by extracting consistent access invariants and
Unlike ACC or F , the MCC provides a more comprehensive detecting violations when requests deviate from these
1
evaluation under class imbalance, which is crucial for assess- learned patterns.
ing BAC violation detection models. • LogAnomaly: A learning-based monitoring method that
To further evaluate the quality of the LLM-based traffic models API traffic as semantic sequences. It works
simulation, we define the API Coverage metric (Cov ) to by learning normal data-flow patterns and identifying
API
jointly capture the diversity and uniformity of API usage: anomalies when sequence consistency is disrupted.
|A |/|A| • BRM: A learning-based BAC detection method that
Cov API = C use V d (9) represents API traffic in a differential geometric space.
API

9
TABLEV
|     |     |     |     |     |     |     | request | learning, | lacks | visibility | into | cross-request |     | patterns; |     |
| --- | --- | --- | --- | --- | --- | --- | ------- | --------- | ----- | ---------- | ---- | ------------- | --- | --------- | --- |
COMPARISONOFBACALARMANDOTHERDETECTIONMETHODS
ACROSSVIOLATIONANDEXPLOITSTESTSETS IVD-HTTP represents the invariant-based methods. It derives
user–resourceinvariantsfromhistoricallogs,soitcannotadapt
API-set Detection Violation Exploits to dynamic access semantics and often produces false alarms
| Methods |     | ACC P R | F1 MCCACC |     | P R | F1 MCC |     |     |     |     |     |     |     |     |     |
| ------- | --- | ------- | --------- | --- | --- | ------ | --- | --- | --- | --- | --- | --- | --- | --- | --- |
IVD-HTTP 75.2 0.0 0.0 0.0 -13.9 34.3 0.0 0.0 0.0 -48.6 when real behaviors deviate from the inferred static patterns.
LogAnomaly 87.5 32.7 35.6 34.0 27.1 86.2 100.0 40.0 57.1 58.2 Additionally, the other three baselines are learning based.
| BRM |     | 83.2 16.0 16.0 | 16.0 | 6.7 22.9 | 16.0 40.0 | 22.9 -44.0 |     |     |     |     |     |     |     |     |     |
| --- | --- | -------------- | ---- | -------- | --------- | ---------- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
API-set1 LogAnomaly applies sequence modeling to identify abnormal
| BACADR     |     | 85.0 36.6 68.0  | 47.6 | 42.3 77.4 | 100.0 40.0 | 57.1 56.8 |                   |          |             |               |            |             |                 |           |     |
| ---------- | --- | --------------- | ---- | --------- | ---------- | --------- | ----------------- | -------- | ----------- | ------------- | ---------- | ----------- | --------------- | --------- | --- |
|            |     |                 |      |           |            |           | data flows,       | yet      | it lacks    | semantic      | awareness  |             | across          | composite |     |
| BACADS     |     | 84.0 33.3 60.0  | 42.9 | 36.4 73.3 | 100.0 35.0 | 51.9 52.7 |                   |          |             |               |            |             |                 |           |     |
|            |     |                 |      |           |            |           | API interactions. |          | BRM         | focuses       | on         | per-request | representations |           |     |
| BacAlarm   |     | 96.4 100.0 64.0 | 78.1 | 78.5 82.0 | 100.0 45.0 | 62.1 60.7 |                   |          |             |               |            |             |                 |           |     |
| IVD-HTTP   |     | 77.8 27.4 74.0  | 40.0 | 35.3 32.9 | 28.6 90.0  | 43.4 0.0  |                   |          |             |               |            |             |                 |           |     |
|            |     |                 |      |           |            |           | and therefore     |          | misses      | cross-request |            | behavioral  | dependencies.   |           |     |
| LogAnomaly |     | 90.9 55.1 54.0  | 54.6 | 49.5 74.5 | 100.0 40.0 | 57.1 58.2 |                   |          |             |               |            |             |                 |           |     |
|            |     |                 |      |           |            |           | BACAD             | extracts | statistical |               | behavioral | features    |                 | but does  | not |
| BRM        |     | 87.6 38.0 38.0  | 38.0 | 31.1 54.3 | 38.0 95.0  | 54.3 33.0 |                   |          |             |               |            |             |                 |           |     |
API-set2
BACADR 95.2 100.0 52.0 68.4 70.3 76.0 100.0 25.0 40.0 43.9 capturecontextualrelationsacrossAPIcalls.Theselimitations
BACADS 93.0 100.0 30.0 46.2 52.8 65.0 0.0 0.0 0.0 0.0 prevent learning based baselines from modeling composite
BacAlarm 98.6 100.0 86.0 92.5 92.0 93.0 100.0 80.0 88.9 86.1 API traffic effectively, while BacAlarm is explicitly designed
| IVD-HTTP   |     | 80.6 10.2 12.0 | 11.0 | 0.2 68.6  | 40.0 20.0  | 26.3 10.3 |          |                |     |     |     |     |     |     |     |
| ---------- | --- | -------------- | ---- | --------- | ---------- | --------- | -------- | -------------- | --- | --- | --- | --- | --- | --- | --- |
| LogAnomaly |     | 93.3 67.4 66.0 | 66.7 | 62.9 81.2 | 100.0 30.0 | 46.2 47.8 | to learn | such patterns. |     |     |     |     |     |     |     |
BRM 87.6 38.0 38.0 38.0 31.1 54.3 38.0 95.0 54.3 33.0 Regarding exploit detection, BacAlarm achieves an av-
API-set3
| BACADR     |     | 97.4 97.4 76.0  | 85.4 | 84.8 87.9 | 100.0 75.0 | 85.7 82.6 |                |          |             |           |               |              |         |              |      |
| ---------- | --- | --------------- | ---- | --------- | ---------- | --------- | -------------- | -------- | ----------- | --------- | ------------- | ------------ | ------- | ------------ | ---- |
|            |     |                 |      |           |            |           | erage absolute |          | improvement |           | of 20.9%      | in           | F 1 and | 23.0%        | in   |
| BACADS     |     | 93.6 95.0 38.0  | 54.3 | 57.8 68.9 | 100.0 30.0 | 46.2 48.4 |                |          |             |           |               |              |         |              |      |
|            |     |                 |      |           |            |           | MCC compared   |          | with        | the       | second-ranked |              | method  | for          | each |
| BacAlarm   |     | 99.2 100.0 92.0 | 95.8 | 95.5 96.0 | 100.0 95.0 | 97.4 96.5 |                |          |             |           |               |              |         |              |      |
|            |     |                 |      |           |            |           | API set.       | Although | BRM         | attains   |               | a relatively |         | high average |      |
| IVD-HTTP   |     | 72.0 11.9 28.0  | 16.7 | 3.5 67.1  | 41.2 35.0  | 37.8 15.8 |                |          |             |           |               |              |         |              |      |
| LogAnomaly |     | 95.4 77.6 76.0  | 76.8 | 74.2 86.8 | 83.3 25.0  | 38.5 36.3 |                |          |             |           |               |              |         |              |      |
|            |     |                 |      |           |            |           | recall of      | 88.1%,   | its low     | precision |               | undermines   |         | user trust   | in   |
| BRM        |     | 87.6 38.0 38.0  | 38.0 | 31.1 54.3 | 38.0 95.0  | 54.3 33.0 |                |          |             |           |               |              |         |              |      |
API-set4 BAC violation alerts and increases the operational burden on
| BACADR |     | 93.2 100.0 32.0 | 48.5 | 54.6 66.0 | 100.0 35.0 | 51.9 52.7 |     |     |     |     |     |     |     |     |     |
| ------ | --- | --------------- | ---- | --------- | ---------- | --------- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
BACADS 91.4 100.0 14.0 24.6 35.8 57.0 100.0 5.0 9.5 19.0 applications. Earlier SOTA methods show limited ability to
BacAlarm 94.2 100.0 42.0 59.2 62.8 71.0 100.0 60.0 75.0 71.9 model interdependent request sequences in composite API
IVD-HTTP 88.6 46.2 86.0 60.1 57.7 88.6 75.0 90.0 81.8 74.2 traffic, which are essential for detecting context-dependent
| LogAnomaly |     | 91.3 57.1 56.0 | 56.6 | 51.7 75.6 | 66.7 20.0 | 30.8 24.8 |     |     |     |     |     |     |     |     |     |
| ---------- | --- | -------------- | ---- | --------- | --------- | --------- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
BRM 87.6 38.0 38.0 38.0 31.1 54.3 38.0 95.0 54.3 33.0 access misuse. As a result, both baselines fail to provide
API-set5
BACADR 93.2 94.4 34.0 50.0 54.4 66.9 100.0 25.0 40.0 43.9 practical exploit detection capability.
| BACADS     |     | 91.6 83.3 20.0      | 32.3 | 38.3 59.8 | 100.0 5.0      | 9.5 19.0  |                 |         |          |     |       |            |           |           |       |
| ---------- | --- | ------------------- | ---- | --------- | -------------- | --------- | --------------- | ------- | -------- | --- | ----- | ---------- | --------- | --------- | ----- |
| BacAlarm   |     | 98.6 100.0 86.0     | 92.5 | 92.0 93.0 | 100.0 90.0     | 94.7 93.0 |                 |         |          |     |       |            |           |           |       |
|            |     |                     |      |           |                |           | Answer          | to RQ1: | BacAlarm |     | shows | the        | strongest |           | over- |
| IVD-HTTP   |     | 18.2 10.9 100.019.6 |      | 10.0 87.1 | 69.0 100.081.6 | 75.2      |                 |         |          |     |       |            |           |           |       |
|            |     |                     |      |           |                |           | all performance |         | among    | all | SOTA  | baselines. | For       | violation |       |
| LogAnomaly |     | 93.7 69.4 68.0      | 68.7 | 65.2 82.3 | 83.3 33.3      | 47.6 45.6 |                 |         |          |     |       |            |           |           |       |
| BRM        |     | 87.6 38.0 38.0      | 38.0 | 31.1 54.3 | 38.0 95.0      | 54.3 33.0 |                 |         |          |     |       |            |           |           |       |
API-set6 detection, it achieves superior results (F1: 81.6%, MCC:
| BACADR   |     | 19.0 9.6 84.0  | 17.2       | -3.9 47.9 | 100.0 65.0 | 78.8 75.5 |           |     |                   |            |      |            |            |          |     |
| -------- | --- | -------------- | ---------- | --------- | ---------- | --------- | --------- | --- | ----------------- | ---------- | ---- | ---------- | ---------- | -------- | --- |
|          |     |                |            |           |            |           | 81.0%).   | For | exploit           | detection, | it   | again      | leads (F1: | 82.9%,   |     |
| BACADS   |     | 33.8 7.6 50.0  | 13.1 -11.4 | 41.0      | 0.0 0.0    | 0.0 0.0   |           |     |                   |            |      |            |            |          |     |
|          |     |                |            |           |            |           | MCC=80.4) |     | while maintaining |            | high | precision, |            | enabling |     |
| BacAlarm |     | 95.4 84.6 66.0 | 74.2       | 72.3 82.3 | 100.0 55.0 | 71.0 68.3 |           |     |                   |            |      |            |            |          |     |
IVD-HTTP 28.6 28.6 100.044.4 0.0 28.6 28.6 100.044.4 0.0 integration with existing access control defenses without
| LogAnomaly |     | 81.0 100.0 33.9 | 50.6 | 51.7 66.9 | 100.0 40.0 | 57.1 58.2 | impacting | benign | users. |     |     |     |     |     |     |
| ---------- | --- | --------------- | ---- | --------- | ---------- | --------- | --------- | ------ | ------ | --- | --- | --- | --- | --- | --- |
| BRM        |     | 87.6 38.0 38.0  | 38.0 | 31.1 54.3 | 38.0 95.0  | 54.3 33.0 |           |        |        |     |     |     |     |     |     |
API-set7
| BACADR |     | 29.1 28.7 100.044.6 |     | 4.4 50.3  | 28.9 100.044.9 | 7.6  |     |     |     |     |     |     |     |     |     |
| ------ | --- | ------------------- | --- | --------- | -------------- | ---- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| BACADS |     | 32.9 30.0 100.046.0 |     | 13.4 53.0 | 30.3 100.046.5 | 15.6 |     |     |     |     |     |     |     |     |     |
BacAlarm 89.0 72.8 98.3 83.7 77.6 91.8 82.6 95.0 88.4 83.7 B. Effectiveness of API Information Extraction (RQ2)
| IVD-HTTP   |     | 10.0 10.0 100.018.2 |      | 0.0 28.6  | 28.5 100.044.4 | 0.0       |             |     |                   |     |     |       |               |     |     |
| ---------- | --- | ------------------- | ---- | --------- | -------------- | --------- | ----------- | --- | ----------------- | --- | --- | ----- | ------------- | --- | --- |
|            |     |                     |      |           |                |           | To evaluate |     | the effectiveness |     | of  | Phase | 1 of BacAlarm |     | in  |
| LogAnomaly |     | 95.2 75.5 75.5      | 75.5 | 72.8 86.4 | 100.0 30.0     | 46.2 47.8 |             |     |                   |     |     |       |               |     |     |
API-set8 BRM 87.6 38.0 38.0 38.0 31.1 54.3 38.0 95.0 54.3 33.0 discovering API endpoint information from raw traffic, we
| BACADR     |     | 99.2 100.0 92.0 | 95.8 | 95.5 96.0 | 100.0 95.0 | 97.4 96.5 |            |                     |     |         |                |                |     |       |     |
| ---------- | --- | --------------- | ---- | --------- | ---------- | --------- | ---------- | ------------------- | --- | ------- | -------------- | -------------- | --- | ----- | --- |
|            |     |                 |      |           |            |           | collected  | an annotated        |     | dataset | during         | the acceptance |     | phase | of  |
| BACADS     |     | 99.2 100.0 92.0 | 95.8 | 95.5 96.0 | 100.0 95.0 | 97.4 96.5 |            |                     |     |         |                |                |     |       |     |
|            |     |                 |      |           |            |           | a one-year | university–industry |     |         | collaboration. |                |     |       |     |
| BacAlarm   |     | 96.2 100.0 62.0 | 76.5 | 77.1 81.0 | 100.0 75.0 | 85.7 82.6 |            |                     |     |         |                |                |     |       |     |
| IVD-HTTP   |     | 56.4 18.2 62.5  | 26.3 | 11.6 54.5 | 38.9 66.9  | 45.0 15.9 |            |                     |     |         |                |                |     |       |     |
| LogAnomaly |     | 91.0 66.9 58.1  | 60.4 | 56.9 80.0 | 91.7 32.3  | 47.6 47.1 |            |                     |     |         |                |                |     |       |     |
TABLEVI
| BRM |     | 87.1 35.3 35.3 | 35.3 | 28.1 50.4 | 35.3 88.1 | 50.4 23.4 |     |     |     |     |     |     |     |     |     |
| --- | --- | -------------- | ---- | --------- | --------- | --------- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
Average BACADR 76.4 70.8 67.3 57.2 50.3 71.1 91.1 57.5 62.0 57.4 EXPERTINFORMATION
| BACADS       |               | 77.4 68.7 50.5    | 44.4       | 39.8 64.3    | 66.3 33.8 | 32.6 31.4   |               |                    |                |            |          |                         |               |       |        |
| ------------ | ------------- | ----------------- | ---------- | ------------ | --------- | ----------- | ------------- | ------------------ | -------------- | ---------- | -------- | ----------------------- | ------------- | ----- | ------ |
|              |               |                   |            |              |           |             | Expert        | Title              |                | Experience |          | Field                   |               |       |        |
| BacAlarm     |               | 96.0 94.7 74.5    | 81.6       | 81.0 86.3    | 97.8 74.4 | 82.9 80.4   |               |                    |                |            |          |                         |               |       |        |
|              |               |                   |            |              |           |             | Expert1       | SeniorEngineer     |                | 5years     |          | DataandPaaSsecurity     |               |       |        |
|              |               |                   |            |              |           |             | Expert2       | SeniorEngineer     |                | 23years    |          | DataandPaaSsecurity     |               |       |        |
|              |               |                   |            |              |           |             | Expert3       | AssistantProfessor |                | 7years     |          | SecurityofsoftwareandAI |               |       |        |
| It works     | by            | learning manifold |            | structures   | of        | normal be-  |               |                    |                |            |          |                         |               |       |        |
| haviors      | and detecting | violations        |            | as geometric |           | deviations. |               |                    |                |            |          |                         |               |       |        |
|              |               |                   |            |              |           |             | We invited    | the                | domain         | experts    | listed   | in                      | Table         | VI to | guide  |
| • BACAD:     | A             | learning-based    | BAC        | detection    | method    | that        |               |                    |                |            |          |                         |               |       |        |
|              |               |                   |            |              |           |             | two master’s  | students           |                | and two    | software | engineers,              |               | who   | inde-  |
| extracts     | behavioral    | features          | from       | API          | traffic.  | It works    |               |                    |                |            |          |                         |               |       |        |
|              |               |                   |            |              |           |             | pendently     | annotated          | the            | extracted  |          | API information         |               | and   | then   |
| by measuring |               | geometric         | deviations | from         | learned   | normal      |               |                    |                |            |          |                         |               |       |        |
|              |               |                   |            |              |           |             | cross-checked |                    | and reconciled |            | their    | annotations             | as            | part  | of the |
| patterns     | to identify   | abnormal          | access     | behaviors.   |           |             |               |                    |                |            |          |                         |               |       |        |
|              |               |                   |            |              |           |             | acceptance    | process.           | The            | process    | involved |                         | approximately |       | 50     |
Regarding violation detection, BacAlarm achieves an av- hours of expert labor. For comparison, we selected several
erage absolute improvement of 21.2% in F and 24.1% in representative unsupervised clustering methods applied to un-
1
MCC compared with the second-ranked method (one of the labeled network traffic, and the brief descriptions of each
four baselines) for each API-set. BRM, which relies on per- method is provided below.

10
• K-means: A partition-based clustering method that • Qwen-Max: A 110B mixture-of-experts language model
groups requests by vectorized feature similarity (e.g., released by Alibaba Cloud. It dynamically activates ex-
tokenizedpathsandparameters).Itsrelianceonstatistical pert subnetworks for each task, enabling efficient com-
similarity makes it a simple baseline for separating API putation and strong performance across diverse NLP
endpoints with distinct structural patterns. benchmarks.
• DBSCAN: A density-based clustering method that • Llama3-405B: A 405B-parameter model from Meta op-
groups closely packed requests while treating isolated timized for large-scale deployment. It offers improved
ones as noise. Its ability to detect clusters of arbitrary contextualcomprehension,long-formreasoning,andmul-
shapehelpscaptureirregularorlow-frequencyAPIaccess tilingual understanding.
patterns that deviate from the main traffic. • DeepSeek-R1: A 671B-parameter mixture-of-experts
• Spectral: A graph-based method that builds a similarity model from DeepSeek AI, featuring strong long-context
graph over requests and partitions it using Laplacian modeling, robust reasoning, and efficient expert routing.
eigenvectors. By leveraging pairwise structural relations, • GPT-4o: A 200B-class OpenAI model optimized for
it can reveal request groups that share consistent API fasterinferencewhilemaintainingstrongreasoning,com-
semantics. prehension, and multimodal performance.
• o1-preview: An OpenAI model enhanced via reinforce-
ment learning to approximate human-like reasoning tra-
jectories,improvingcoherenceandproblem-solvingabil-
ities.
• GPT-5: The next-generation flagship model from Ope-
nAI, designed with advanced reasoning, stronger long-
context understanding, and improved performance across
multimodal and agentic tasks.
• IGDF: An iterative data generation framework com-
bining large language models with dual-channel filter-
ing. It alternates between LLM-based sample generation
Fig.5. PerformanceComparisononAPIEndpointDiscoveryUsingPrecision
andRecallMetrics. andexpert/pseudo-modelfilteringtoproducehigh-quality
synthetic API request datasets.
For a complete list of API endpoints, we evaluate each
• VSF: A simulation-based data generation method that
methodusingprecisionandrecall.AsshowninFig.5,Phase1
constructs synthetic API behaviors by modeling variable
of BacAlarm consistently outperforms all baselines on both
states and function flows. It creates controllable and
metrics.
diverse request patterns for evaluating anomaly detection
On precision, BacAlarm achieves 95.7% on Memos and
under structured scenarios.
100% on Humhub, exceeding the second-best baselines by
1.3% and 5.8%, respectively. This higher precision indicates
TABLEVII
that BacAlarm can more accurately distinguish true API
EVALUATIONOFAPICOVERAGEANDGENERATIONEFFICIENCYACROSS
endpoints from structurally similar but semantically unrelated DIFFERENTDATAGENERATIONMETHODS
traffic.
Humhub Memos
On recall, BacAlarm reaches 95.8% on Memos and 100% LLM
CovAPI USD Hour CovAPI USD Hour
on Humhub, outperforming the next-best baselines by 8.3%
Qwen-Max 139.0 109.8 0.7 158.3 62.4 0.8
and 11.1%. The higher recall demonstrates that BacAlarm Llama3 131.7 6.6 0.8 134.0 3.8 0.7
can recover a more complete set of API endpoints, including DeepSeek-R1 141.7 4.1 10.1 214.2 2.8 8.9
GPT-4o 140.8 98.8 0.5 176.2 56.3 0.4
infrequent or sparsely observed ones that clustering baselines
O1-preview 153.5 394.7 0.4 207.7 225.3 0.4
tend to miss.
GPT-5 143.6 99.3 0.5 181.3 61.3 0.4
IGDF 91.7 23.1 20.1 96.0 25.3 15.2
Answer to RQ2: Phase 1 of BacAlarm achieves the VSF† 131.7 - 0.4 134.0 - 0.5
best overall performance, with both precision and recall Ours 162.5 3.7 10.9 249.7 2.1 9.2
consistently exceeding 95% across datasets. These results †VSFperformsvariablesubstitutionwithoutinvokinganyLLM,
soitincursnoadditionalcost.
show that our approach can reliably extract complete and
accurate API endpoint information from unlabeled traffic,
In terms of generation efficiency, DeepSeek-R1 achieves
indicating that it can replace manual efforts.
the highest Cov in both applications, with scores of 162.5
API
for Humhub and 249.7 for Memos, as shown in Table VII.
C. Effectiveness of Simulated Data Generation (RQ3)
ThisresultdemonstratesthatDeepSeek-R1generatesthemost
To evaluate the effectiveness of Phase 2 of BacAlarm in diverse and balanced API traffic, likely attributed to its longer
simulating realistic API traffic, we select six popular LLMs reasoning chain. However, this advantage is accompanied by
ascandidateAPITrafficGeneratorsand2simulationmethods significantly long data generation time consumption, exceed-
used in API traffic generation. The compared methods are ing 10 hours, compared with under 1 hour for other models.
introduced as follows. Despitethelong-termcost,DeepSeek-R1remainshighlycost-

11
TABLEVIII
PERFORMANCEOFADMSTRAINEDWITHDIFFERENTSIMULATIONMETHODSONHUMHUBANDMEMOS
|     |     |     |     | Humhub |     |     |     |     |     |     | Memos |     |     |
| --- | --- | --- | --- | ------ | --- | --- | --- | --- | --- | --- | ----- | --- | --- |
Data
Generator AnomalyDetection StatisticalEnsemble HeterogeneousEnsemble AnomalyDetection StatisticalEnsemble HeterogeneousEnsemble
ACC P R F1 MCCACC P R F1 MCCACC P R F1 MCCACC P R F1 MCCACC P R F1 MCCACC P R F1 MCC
Qwen-Max 80.827.054.036.0 28.3 96.1 80.9 80.080.5 78.3 95.0100.049.666.3 68.5 84.644.667.553.7 46.4 73.1 27.9 65.039.0 28.9 76.931.161.941.4 31.6
Llama3 81.829.458.839.2 32.3 95.4 80.7 70.475.2 72.9 94.2 87.9 49.263.1 63.2 80.534.351.941.3 31.1 49.5 10.4 36.916.2 -7.9 69.314.727.519.1 2.5
DeepSeek-R1 75.914.829.619.7 8.0 87.4 43.7 91.259.1 57.7 88.7 46.6 91.261.7 60.2 72.113.220.015.9 0.0 44.3 18.4 93.830.8 22.0 43.217.991.930.0 20.1
GPT-4o 82.932.264.442.9 37.0 93.2100.032.448.9 54.9 95.0100.049.666.3 68.5 87.451.778.162.2 56.7 62.3 22.1 73.133.9 23.1 78.432.961.342.8 33.2
o1-preview 80.325.851.634.4 26.3 96.2100.062.476.9 77.4 96.1100.061.275.9 76.6 88.955.483.866.7 62.2 88.5100.013.123.2 34.1 90.162.562.562.5 56.8
GPT-5 75.614.028.018.7 6.7 89.6 48.9 81.261.1 57.9 91.3 54.5 79.664.7 61.4 76.524.436.929.4 16.5 44.1 17.4 86.329.0 17.1 42.618.698.831.3 24.3
IGDF§
81.228.056.037.3 30.0 - - - - - - - - - - 89.957.987.569.7 65.9 - - - - - - - - - -
VSF 75.513.827.618.4 6.3 21.2 1.2 8.8 2.2 -45.1 23.3 1.6 10.8 2.7 -41.8 88.955.483.866.7 62.2 10.3 2.9 17.5 4.9 -63.4 28.7 1.5 6.9 2.5 -42.2
Ours‡ 82.731.863.642.4 36.3 96.4 78.7 87.282.7 80.8 97.2100.072.484.0 83.9 89.356.285.067.7 63.4 55.5 21.8 91.935.3 28.5 94.479.976.978.3 75.1
§SinceIGDFlacksmaliciousannotations,itislimitedtotraininganomalydetectionmodels.
‡OurmethodusesDeepSeek-R1asthebackbone,withtheBacAlarm-basedretrieval-augmentedandahallucination-eliminationphaseintegratedintothe
APItrafficgenerationpipeline.
efficient,withthecostsofonly$3.7forHumhuband$2.1for D. Effectiveness of Sequential Feature (RQ4)
| Memos – | approximately |     | 4% of | the cost | required | by  | GPT-5. |                |     |         |                |          |            |
| ------- | ------------- | --- | ----- | -------- | -------- | --- | ------ | -------------- | --- | ------- | -------------- | -------- | ---------- |
|         |               |     |       |          |          |     |        | To investigate |     | whether | the sequential | features | introduced |
In terms of detection performance, we evaluate how in BacAlarm truly support correct classification, we examine
well different simulation methods support the training of their SHAP contributions on both Humhub and Memos, as
| anomalydetectorsbytestingthreeanomalydetectionmethods: |           |          |                   |        |             |          |           | shown | in Fig. | 6.  |     |     |     |
| ------------------------------------------------------ | --------- | -------- | ----------------- | ------ | ----------- | -------- | --------- | ----- | ------- | --- | --- | --- | --- |
| Anomaly                                                | Detection | (VAE-CNN |                   | [47]), | Statistical |          | Ensemble  |       |         |     |     |     |     |
| (Random                                                | Forest    | [48]),   | and Heterogeneous |        |             | Ensemble | (Gate-    |       |         |     |     |     |     |
| CatboostNet,                                           | Cf.       | Section  | IV-C).            | As     | shown       | in Table | VIII, the |       |         |     |     |     |     |
H
data generated by our method consistently leads to strong status(403)
| performance | across | both | Humhub | and | Memos. |     |     |     | H   |     |     |     |     |
| ----------- | ------ | ---- | ------ | --- | ------ | --- | --- | --- | --- | --- | --- | --- | --- |
status(200)
F
On Humhub, our Heterogeneous Ensemble Model trained UniquePathCount e
a
ut
on simulated data achieves an MCC of 84.0% and an F H SUM(status) er
|           |            |     |             |     |          |      |             | 1                 |     |     |     |     | V    |
| --------- | ---------- | --- | ----------- | --- | -------- | ---- | ----------- | ----------------- | --- | --- | --- | --- | ---- |
| of 83.9%, | surpassing | the | second-best |     | baseline | (the | Statistical |                   |     |     |     |     |      |
|           |            |     |             |     |          |      |             | AveragePathLength |     |     |     |     | ul a |
e
| Ensemble | Model | trained | on Qwen-Max |     | samples) |     | by 3.5 and |     |     |     |     |     |     |
| -------- | ----- | ------- | ----------- | --- | -------- | --- | ---------- | --- | --- | --- | --- | --- | --- |
H method
| 5.6 percentage | points, | respectively. |     |     | Besides, | our | model also |     |     |     |     |     |     |
| -------------- | ------- | ------------- | --- | --- | -------- | --- | ---------- | --- | --- | --- | --- | --- | --- |
attains an accuracy of 97.2%, a precision of 100.0%, and a API-syntax
| recall of | 72.4%, | collectively | reflecting |     | a consistently |     | strong |     |     |     |     |     |     |
| --------- | ------ | ------------ | ---------- | --- | -------------- | --- | ------ | --- | --- | --- | --- | --- | --- |
and well-balanced detection capability. SHAP Value of Detector on Humhub
| On Memos,   | our        | method | achieves           | an  | MCC | of 78.3% | and an    |     |                 |     |     |     |     |
| ----------- | ---------- | ------ | ------------------ | --- | --- | -------- | --------- | --- | --------------- | --- | --- | --- | --- |
| F of 75.1%, | surpassing |        | the second-highest |     |     | results  | (from the |     |                 |     |     |     |     |
| 1           |            |        |                    |     |     |          |           |     | H Trans(status) |     |     |     |     |
VAE-CNNmodeltrainedonIGDFsamples)by8.6%inMCC
H SUM(status)
| and9.2%inF | .Additionally,ourapproachattainsanaccuracy |     |     |     |     |     |     |     |     |     |     |     |     |
| ---------- | ------------------------------------------ | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
|            | 1                                          |     |     |     |     |     |     |     |     |     |     |     | F   |
of 94.9%, a precision of 79.9%, and a recall of 76.9%, TotalPathCount e
ut a
StdParamCount
| demonstratingstrongoverallperformanceacrossallevaluation |     |     |     |     |     |     |     |     |     |     |     |     | er  |
| -------------------------------------------------------- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
V
dimensions.Theseresultsshowthatoursimulateddataenables UniquePathCount a
ul
| substantiallymoreeffectivegeneralization,capturingabroader |     |     |     |     |     |     |     |     |     |     |     |     | e   |
| ---------------------------------------------------------- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
H
status(200)
andmorebalancedrangeofbehavioralpatternsthanotherdata
API-syntax
generators.
SHAP Value of Detector on Memos
| Answer        | to RQ3:  | The           | BAC         | violation | detector | trained         | on        |        |                                                    |               |          |               |          |
| ------------- | -------- | ------------- | ----------- | --------- | -------- | --------------- | --------- | ------ | -------------------------------------------------- | ------------- | -------- | ------------- | -------- |
| the simulated |          | data produced |             | by our    | Phase    | 2               | simulator |        |                                                    |               |          |               |          |
|               |          |               |             |           |          |                 |           | Fig.6. | SHAPSummaryValueofFeatureImportanceAcross2Project. |               |          |               |          |
| achieves      | the best | detection     | performance |           | on       | both            | Humhub    |        |                                                    |               |          |               |          |
| and Memos.    | While    | the           | simulator   | is        | slower   | than rule-based |           |        |                                                    |               |          |               |          |
|               |          |               |             |           |          |                 |           | For    | Humhub,                                            | entropy-based | features | of sequential | features |
generation, its offline nature and low marginal cost make it introducedbyussuchasH ,H ,andH
|     |     |     |     |     |     |     |     |     |     |     | status(403) | status(200) | SUM(status) |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | ----------- | ----------- | ----------- |
apracticalandreliableapproachforproducinghigh-quality
consistentlyrankamongthemostinfluentialpredictors,reflect-
| traffic when | accurate | BAC | modeling |     | is required. |     |     |          |             |                |        |                |             |
| ------------ | -------- | --- | -------- | --- | ------------ | --- | --- | -------- | ----------- | -------------- | ------ | -------------- | ----------- |
|              |          |     |          |     |              |     |     | ing the  | strong      | discriminative | power  | of status-code | concentra-  |
|              |          |     |          |     |              |     |     | tion and | uncertainty | patterns       | within | its complex    | interaction |

12
flows. Additionally, for Memos, sequential features also play in improving data correctness. Removing SF (w/o-SF) also
a central role, with H and H emerging as impacts performance, with declines of 9.5 in F and 11.7 in
Trans(status) SUM(status) 1
key contributors that capture the temporal variations and dis- MCC, showing that sequential information remains important
tributional shifts in status-code sequences. The prominence of even in this application.
thesefeaturesinbothsystemsdemonstratesthatthesequential
characteristics we introduced are broadly effective: regardless Answer to RQ5: The ablation study shows that all core
of system complexity, modeling status-code dynamics across components of BacAlarm are indispensable, as removing
request sequences provides stable and substantial benefits for AG, HE, or SF consistently results in notable performance
BAC detection, enabling the model to recognize context- degradation across both Humhub and Memos.
dependent anomalies that are not detectable through single-
request features alone. VII. DISCUSSION
A. Complementarity with Existing Built-in Protection Mecha-
Answer to RQ4: The sequential features introduced in nisms
Phase 3 of BacAlarm are highly effective for detecting
In practical enterprise settings, BacAlarm is deployed as an
BAC violations. Across both Humhub and Memos, SHAP
additional protection layer on top of existing access control
analysis reveals that our two newly designed sequential
mechanisms. Since our approach relies on collecting API
feature types consistently rank among the most influential
traffic within a time window to extract behavioral features,
predictors and play a critical role in detecting BAC viola-
it is typically applied only to security-critical APIs to limit
tions.
overhead and avoid unnecessary false-positive handling. The
framework also supports flexible intervention strategies. Or-
ganizations can choose how to respond to suspicious activity
E. Ablation Study (RQ5)
basedonitsfrequency,ratherthanenforcingimmediateblock-
To investigate the contribution of each component in Ba-
ing.Inouruniversity–industrycollaborations,thisoftenmeans
cAlarm, we conduct comprehensive ablation studies by sepa-
starting with mild actions such as warnings or temporary rate
ratelyremovingtheRAG(AG),theHallucinationElimination
limits,andescalatingtostricterblockingonlywhensuspicious
(HE), and the Sequential Features (SF). The evaluation is
behavior persists. This design allows BacAlarm to strengthen
carried out on two benchmark applications, Humhub and
existing defenses while keeping operational cost and user
Memos. The detailed results are presented in Table IX.
impact low.
To evaluate the practical effectiveness of BacAlarm, we
TABLEIX
THEEFFECTIVENESSOFEACHCOMPONENTINBACALARM. deployed it alongside the built-in access control mechanisms
of two applications, Humhub and Memos. This configura-
App Setting ACC P R F1 MCC
tion mirrors real-world scenarios where BacAlarm acts as a
w/o-AG 95.8(↓1.7) 94.5(↓5.5) 62.0(↓10.4) 74.9(↓9.1) 74.6(↓9.4)
Humhub w/o-HE 92.5(↓4.9) 58.2(↓41.8) 89.6(↑17.2) 70.6(↓13.9) 68.5(↓15.3) complementary layer rather than a replacement for existing
w/o-SF 91.0(↓6.1) 67.1(↓32.9) 19.6(↓52.8) 30.3(↓53.6) 33.0(↓50.5) security protections. The results are presented in Table X.
w/o-AG 45.0(↓49.4) 19.2(↓60.6) 98.8(↑22.0) 32.2(↓46.1) 25.8(↓49.6)
Memos w/o-HE 47.4(↓47.0) 18.8(↓61.0) 90.0(↑13.1) 31.2(↓47.2) 21.7(↓53.9) TABLEX
w/o-SF 91.7(↓2.7) 67.9(↓12.0) 70.0(↓6.9) 68.9(↓9.5) 64.1(↓11.7) PERFORMANCECOMPARISONOFBUILT-INPROTECTIONMECHANISMS
WITHANDWITHOUTBACALARM.
“w/o-AG”,“w/o-HE”,and“w/o-SF”denotetheremovalofRAG,Hallucina-
tionElimination,andSequentialFeatures,respectively. Application Detection ACC P R F1 MCC FPR
Built-inOnly 96.0 100.0 60.0 75.0 75.8 0.0
As shown in Table IX, removing any component leads Humhub Built-in+BacAlarm 99.6 100.0 96.0 97.9 97.7 0.0
to a performance decline, validating the necessity of each Built-inOnly 96.0 100.0 60.0 75.0 75.8 0.0
Memos
component. Notably, excluding the Hallucination Elimination Built-in+BacAlarm 89.1 72.8 98.3 83.7 77.7 14.7
(w/o-HE) results in the most significant decline on Humhub, ForHumhub,thestandalonebuilt-inmechanismachievesan
with precision dropping by 41.8, F 1 by 13.9, and MCC by ACC of 96.0%, with a perfect Precision at 100.0% but a low
15.3, highlighting its crucial role in ensuring data reliability. Recall at 60.0%, resulting in an F of 75.0%. This indicates
1
The performance degradation from removing the RAG (w/o- significant undetected violations. After integrating BacAlarm,
AG)isrelativelyminor,withF 1 decreasingby9.1andMCCby ACCincreasesto99.6%,Recallimprovesdrasticallyto96.0%,
9.4, possibly because DeepSeek-R1 supports long input con- and F reaches 97.9%. Notably, Precision remains at 100.0%,
1
texts (up to 128k tokens) [49], which reduces dependence on and False Positive Rate (FPR) stays at 0.0%.
external RAG techniques [50]. The Sequential Features (SF) In the case of Memos, integrating BacAlarm drives Recall
is also essential, as its removal (w/o-SF) causes substantial to 98.3% and boosts F to 83.7%. While Precision drops to
1
declinesinprecision(32.9),recall(52.8),F (53.6),andMCC 72.8% and FPR rises to 14.7%, MCC still increases from
1
(50.5), demonstrating the importance of modeling temporal 75.8% to 77.7%, reflecting a more balanced and effective
patterns in API traffic sequences. detection capability overall.
OnMemos,removingAG(w/o-AG)leadstolargedecreases These results show that BacAlarm consistently enhances
in F (46.1) and MCC (49.6), despite recall increasing due detection across different applications. It improves recall and
1
to overprediction. Similarly, removing HE (w/o-HE) reduces overall effectiveness, especially in identifying BAC violations
F by 47.2 and MCC by 53.9, again confirming its role that built-in mechanisms tend to miss.
1

13
B. Simulated Data Enables BAC Violation Detection VIII. THREATTOVALIDITY
Construct validity: Since BAC violations are low-
Ourresearchconfirmsthefeasibilityofgeneratingsimulated
frequency events, we adopt F and MCC, which have bet-
data for BAC issues based on LLMs and using it for the 1
ter discriminative ability for the performance of imbalanced
training of detection models. BAC violations typically arise
learning.
from cross-role or cross-session sequences rather than indi-
Internal validity: The inaccessible of project specific traf-
vidual requests, rendering them underrepresented in real data
fic data with BAC violations precludes direct comparisons
distributions. Leveraging domain-specific knowledge, LLMs
between simulated and real-world data during training. The
can systematically construct these composite behaviors, en-
public datasets employed are cross-project in nature, whereas
abling models to learn access transitions in low-density or
our simulated data is purpose-built for the tested APIs. Con-
unseen regions of the feature space. The simulation enhances
sequently, the variable control in RQ2 has limitations, and
generalization and facilitates decision boundary learning [51].
our results only demonstrate that, relative to these exclusively
Additionally, simulated composite API traffic preserves the
available public datasets, our simulated dataset enables more
statistical properties and feature schema of real traffic, ensur-
effective model training for the specific task of BAC.
ing compatibility with existing detection pipelines. By inject-
ingpreciselabelsforeachaccesscontext,simulationfacilitates
Conclusionvalidity:Weanalyzedthecontributionsofeach
supervised and semi-supervised training on structural patterns componentoftheBacAlarmthroughablationexperimentsand
that are otherwise ambiguous, enabling robust learning of evaluated the contribution of each training feature via SHAP
temporal and relational indicators critical to BAC violation values, thereby demonstrating the value of the innovative
detection [52]. points in this study.
External validity: Our test data (API-sets) are traffic data
<!-- 변환 깨짐: 원본 p.13 표 11과 오른쪽 본문이 같은 줄에 섞임. 원본 참조 -->
TABLEXI
generated through real and valid accesses by multiple experts
EVALUATIONOFBACDETECTORTRAINEDBYREALAPITRAFFIC
PERFORMANCEUSING10-FOLDCROSS-VALIDATION. based on real reported CVEs, and we have conducted strict
screening on the data. However, even so, these data were
Application ACC P R F1 MCC
notdirectlyobtainedfromrealonlineoperatingenvironments,
Humhub 97.6(1.2) 89.7(5.5) 93.5(5.5) 91.4(4.1) 90.1(4.8)
which may pose a threat to the validity of the research
Memos 97.1(1.8) 90.8(9.6) 90.3(7.8) 90.0(5.6) 88.7(6.2)
conclusions. Although our test set is already large enough
To further explore the gap between training models with (compared with existing research), the effectiveness of our
simulated data and real data, we trained an Ensemble model method in more projects and its detection capability against
using the test data introduced in Section V-B and conducted attacks that may be suffered by CVEs not yet reported both
10-fold cross-validation. Specifically, We treat the test data as require further validation.
real data because it is a dataset established through manual
access based on CVE reports. In the 10-fold validation, we IX. CONCLUSION
randomly divided the real data, with 90% used as the training
To enhance the detection of BAC violations, we propose
set and 10% as the test set. The results are shown in Ta-
BacAlarm, a pioneering approach that utilizes composite API
bleXI.BycomparingtheperformanceofBacAlarmpresented
traffic generated by LLMs. BacAlarm introduces two core
in Table VIII with these results, we observe a discrepancy
innovations: 1) we present a composite API traffic generation
between using simulated data and directly using real data for
mechanism based on LLMs, which addresses the critical
model training, indicating that BacAlarm still has room for
challenge of scarce real-world datasets that stem from the
improvement and requires future research.
design constraints of RESTful architectures. By parsing API
Inthisstudy,theBACviolationsinthesimulateddatawere
semantics and contextual correlations, it generates diverse
generatedbasedontheknowledgeinherentinLLMs,whilethe
simulated access requests with business logic, filling the gaps
real data were obtained by reproducing attacks based on CVE
in coverage and semantic richness of data collection. 2) We
reports. Strictly speaking, the real data cannot fully represent
trained a detection model with both sequential and static fea-
live network data. If live network data (regrettably, these data
tures; the multidimensional feature modeling can characterize
are unobtainable [53]) were used for testing, the real data we
the dynamic runtime information of multiple related traffic
established would also have limitations: training models with
streams. By fusing dynamic interaction patterns with static
themmightleadtoinsufficientgeneralizationcapabilities,and
semantic rules, the model’s accuracy in identifying context-
they do not cover undisclosed CVEs.
dependent violations is improved. Our research demonstrates
Furthermore, the target of BAC violation detection is the the significant value of LLM-generated simulated data in
traffic generated by undiscovered CVEs. Therefore, we did privacy-sensitive domains such as software security, where
not provide disclosed CVEs as knowledge to the large model, real-world datasets are often scarce or restricted.
asthiswouldunderminethecredibilityofourtestresults.Ad-
ditionally, the excellent results obtained from cross-validation
DATAAVAILABILITY
based on real data may be attributed to the fact that both the
randomly split training and test sets contain traffic related to All source code and datasets used in this work
the same CVEs. As a result, the cross-validation results are are open source, and available at https://figshare.com/s/
highly ideal. f1e41b9a2bcbb497765b.

14
REFERENCES [22] J. Bogner, S. Kotstein, and T. Pfaff, “Do restful api design rules have
an impact on the understandability of web apis?” Empirical Software
[1] Salt Security, “API Security Trends 2025,” https://salt.security/ Engineering,vol.28,no.6,p.132,2023.
api-security-trends,2025. [23] M. Monshizadeh, P. Naldurg, and V. N. Venkatakrishnan, “Mace:
[2] R. Sun, Q. Wang, and L. Guo, “Research towards key issues of api Detecting privilege escalation vulnerabilities in web applications,” in
security,” in Proceedings of the 8th China Cyber Security Annual Proceedings of the 21st ACM SIGSAC Conference on Computer and
Conference(CNCERT). Springer,2021,pp.179–192. CommunicationsSecurity(CCS). ACM,2014,pp.690–701.
[3] OWASP Foundation, “OWASP API Security Top 10 – 2023,” https: [24] M. Kushnir, O. Favre, M. Rennhard, D. Esposito, and V. Zahnd,
//owasp.org/API-Security/editions/2023/en/0x00-header/,2023. “Automated black box detection of http get request-based access con-
[4] E.Almushiti,R.Zaki,N.Thamer,andR.Alshaya,“Aninvestigationof trol vulnerabilities in web applications,” in Proceedings of the 7th
broken access control types, vulnerabilities, protection, and security,” InternationalConferenceonInformationSystemsSecurityandPrivacy
in Proceedings of the 1st International Conference on Innovation (ICISSP). SciTePress,2021,pp.204–216.
of Emerging Information and Communication Technology (ICIEICT). [25] G. Deepa, P. S. Thilagam, A. Praseed, and A. R. Pais, “Detlogic: A
IEEE,2023,pp.253–269. black-box approach for detecting logic vulnerabilities in web applica-
[5] S. Mosavi, C. Islam, M. A. Babar, S. Abuadbba, and K. Moore, “De- tions,” Journal of Network and Computer Applications, vol. 109, pp.
tectingmisuseofsecurityapis:Asystematicreview,”ACMComputing 89–109,2018.
Surveys,vol.56,no.3,pp.1–35,2023. [26] M.Le,A.Stavrou,andB.B.Kang,“Doubleguard:Detectingintrusions
[6] V. Singh, C. Korlu, O. Orcun, and W. K. Assunção, “Experiences on in multitier web applications,” IEEE Transactions on Dependable and
using large language models to re-engineer a legacy system at volvo SecureComputing,vol.9,no.4,pp.512–525,2011.
group,” in Proceedings of the 32nd IEEE International Conference on [27] X. Li, W. Yan, and Y. Xue, “Sentinel: Securing database from logic
SoftwareAnalysis,EvolutionandReengineering(SANER). IEEE,2025, flawsinwebapplications,”inProceedingsofthe2ndACMConference
pp.102–112. on Data and Application Security and Privacy (CODASPY). ACM,
[7] F.Sun,L.Xu,andZ.Su,“Staticdetectionofaccesscontrolvulnerabil- 2012,pp.25–36.
itiesinwebapplications,”inProceedingsofthe20thUSENIXSecurity [28] H. J. Kang and D. Lo, “Active learning of discriminative subgraph
Symposium(USENIXSecurity). USENIXAssociation,2011,pp.71–85. patterns for api misuse detection,” IEEE Transactions on Software
[8] K. Goseva-Popstojanova and A. Perhinschi, “On the capability of Engineering,vol.48,no.8,pp.2761–2783,2021.
static code analysis to detect security vulnerabilities,” Information and [29] Y. Tian, X. Wang, H. Sun, Y. Zhao, C. Guo, and X. Liu, “Automati-
SoftwareTechnology,vol.68,pp.18–33,2015. cally generating api usage patterns from natural language queries,” in
[9] A. Ghaleb, J. Rubin, and K. Pattabiraman, “Achecker: Statically de- Proceedingsofthe25th Asia-PacificSoftwareEngineeringConference
tectingsmartcontractaccesscontrolvulnerabilities,”inProceedingsof (APSEC). IEEE,2018,pp.59–68.
the45thIEEE/ACMInternationalConferenceonSoftwareEngineering [30] “Fur-api,”https://github.com/yijunL/FUR-API,2024.
(ICSE). IEEE,2023,pp.945–956. [31] P.He,J.Zhu,Z.Zheng,andM.R.Lyu,“Drain:Anonlinelogparsing
[10] L.Lin,J.Ye,C.Wang,andR.Wu,“Paten:Identifyingunpatchedthird- approach with fixed depth tree,” in Proceedings of the 24th IEEE
party apis via fine-grained patch-enhanced ast-level signature,” IEEE International Conference on Web Services (ICWS). IEEE, 2017, pp.
TransactionsonSoftwareEngineering,2025. 33–40.
[11] S. E. H. Chehade, F. Hantke, and B. Stock, “403 forbidden? ethically [32] P. He, S. Wang, S. Chowdhury, and T.-H. Chen, “Evaluating the
evaluating broken access control in the wild,” in Proceedings of the effectivenessandefficiencyofdemonstrationretrieversinragforcoding
46thIEEESymposiumonSecurityandPrivacy(SP). IEEE,2025,pp. tasks,” in Proceedings of the 32nd IEEE International Conference on
3218–3235. SoftwareAnalysis,EvolutionandReengineering(SANER). IEEE,2025,
[12] F.Liu,Y.Zhang,E.Li,W.Meng,Y.Shi,Q.Wang,C.Wang,Z.Lin,and pp.500–510.
M. Yang, “Bacscan: Automatic black-box detection of broken-access- [33] K.Goseva-Popstojanova,G.Anastasovski,andR.Pantev,“Classification
controlvulnerabilitiesinwebapplications,”inProceedingsofthe32nd of malicious web sessions,” in Proceedings of the 21st International
ACM Conference on Computer and Communications Security (CCS). Conference on Computer Communications and Networks (ICCCN).
ACM,2025. IEEE,2012,pp.1–9.
[13] P.Marinescu,C.Parry,M.Pomarole,Y.Tian,P.Tague,andI.Papagian- [34] S.C.JeevaandE.B.Rajsingh,“Intelligentphishingurldetectionusing
nis,“Ivd:Automaticlearningandenforcementofauthorizationrulesin association rule mining,” Human-centric Computing and Information
onlinesocialnetworks,”inProceedingsofthe38thIEEESymposiumon Sciences,vol.6,pp.1–19,2016.
SecurityandPrivacy(SP). IEEE,2017,pp.1094–1109. [35] M.Christodorescu,M.Shirvanian,andS.Zawoad,“Privacy-preserving
[14] X.LiandY.Xue,“Block:Ablack-boxapproachfordetectionofstate application-to-applicationauthenticationusingdynamicruntimebehav-
violationattackstowardswebapplications,”inProceedingsofthe27th iors,”arXivpreprintarXiv:2211.13195,2022.
Annual Computer Security Applications Conference (ACSAC). ACM, [36] U. Aharon, R. Dubin, A. Dvir, and C. Hajaj, “A classification-by-
2011,pp.247–256. retrieval framework for few-shot anomaly detection to detect api in-
[15] L. Karimi, M. Aldairi, J. Joshi, and M. Abdelhakim, “An automatic jection,”Computers&Security,vol.150,p.104249,2025.
attribute-basedaccesscontrolpolicyextractionfromaccesslogs,”IEEE [37] E. Almushiti, R. Zaki, N. Thamer, and R. Alshaya, “An investigation
TransactionsonDependableandSecureComputing,vol.19,no.4,pp. ofbrokenaccesscontroltypes,vulnerabilities,protection,andsecurity,”
2304–2317,2021. in Proceedings of the 2nd International Conference on Innovation of
[16] W.Meng,Y.Liu,Y.Zhu,S.Zhang,D.Pei,Y.Liu,Y.Chen,R.Zhang, Emerging Information and Communication Technology. IEEE, 2023,
S.Tao,P.Sunetal.,“Loganomaly:Unsuperviseddetectionofsequential pp.253–269.
andquantitativeanomaliesinunstructuredlogs.”inProceedingsofthe [38] X. Zhang, Y. Xu, Q. Lin, B. Qiao, H. Zhang, Y. Dang, C. Xie,
28th International Joint Conference on Artificial Intelligence (IJCAI). X.Yang,Q.Cheng,Z.Lietal.,“Robustlog-basedanomalydetectionon
IJCAI,2019,pp.4739–4745. unstablelogdata,”inProceedingsofthe201927thACMjointmeeting
[17] Y. Liu, H. Yu, F. Dai, X. Gu, C. Cui, B. Li, and W. Wang, “Fur- on European software engineering conference and symposium on the
api: Dataset and baselines toward realistic api anomaly detection,” in foundationsofsoftwareengineering,2019,pp.807–817.
Proceedings of the 49th IEEE International Conference on Acoustics, [39] X. Liu, J. Zhang, B. Su, Z. Shang, J. Zhao, and Z. Dong, “Api
SpeechandSignalProcessing(ICASSP). IEEE,2024,pp.4525–4529. behavioranomalydetectionmethodbasedondeeplearningandadaptive
[18] Q.Wang,X.Zhao,J.Guo,J.Xue,andB.Zhao,“Researchonnetwork clustering,” in Proceedings of the 5th International Conference on
behavior risk measurement method based on traffic analysis,” Security Frontiers Technology of Information and Computer (ICFTIC). IEEE,
andCommunicationNetworks,vol.2023,no.1,p.4501050,2023. 2023,pp.926–931.
[19] A.Anas,A. A.Alhelbawy,S. E.Gamal,andB. Youssef,“Bacad:Ai- [40] H. G. . C. KG, “Humhub - open source enterprise social network,”
based framework for detecting vertical broken access control attacks,” https://www.humhub.com/en/,2025.
EgyptianInformaticsJournal,vol.28,no.6,p.100571,2024. [41] usememos, “Memos - open source, self-hosted note-taking app,”
[20] European Union, “General Data Protection Regulation,” https:// https://www.usememos.com/,2025.
gdpr-info.eu/,2024. [42] N. Li, Z. Lu, Y. Ma, Y. Chen, and J. Dong, “A malicious program
[21] F.Petrillo,P.Merle,N.Moha,andY.-G.Guéhéneuc,“Arerestapisfor behavior detection model based on api call sequences,” Electronics,
cloud computing well-designed? an exploratory study,” in Proceedings vol.13,no.6,p.1092,2024.
of the 14th International Conference on Service-Oriented Computing [43] L. Cui, J. Cui, Y. Ji, Z. Hao, L. Li, and Z. Ding, “Api2vec: Learning
(ICSOC). Springer,2016,pp.157–170. representationsofapisequencesformalwaredetection,”inProceedings

15
of the 32nd ACM SIGSOFT International Symposium on Software
TestingandAnalysis(ISSTA),2023,pp.261–273.
[44] U. Galassi, A. Giordana, L. Saitta, and M. Botta, “Learning profiles
based on hierarchical hidden markov model,” in Proceedings of the
14thInternationalSymposiumonMethodologiesforIntelligentSystems
(ISMIS). Springer,2005,pp.47–55.
[45] A. Bovenzi, F. Brancati, S. Russo, and A. Bondavalli, “An os-level
frameworkforanomalydetectionincomplexsoftwaresystems,”IEEE
TransactionsonDependableandSecureComputing,vol.12,no.3,pp.
366–372,2014.
[46] S.-W. Hsiao, Y. S. Sun, M. C. Chen, and H. Zhang, “Cross-level
behavioralanalysisforrobustearlyintrusiondetection,”inProceedings
of the 8th IEEE International Conference on Intelligence and Security
Informatics(ISI). IEEE,2010,pp.95–100.
[47] Z. Chen, C. K. Yeo, B. S. Lee, and C. T. Lau, “Autoencoder -
basednetworkanomalydetection,”inProceedingsofthe17thWireless
TelecommunicationsSymposium(WTS). IEEE,2018,pp.1–5.
[48] T.-H. Lin and J.-R. Jiang, “Anomaly detection with autoencoder and
random forest,” in Proceedings of the 18th International Computer
Symposium(ICS). IEEE,2020,pp.96–99.
[49] D.Guo,D.Yang,H.Zhang,J.Song,R.Zhang,R.Xu,Q.Zhu,S.Ma,
P.Wang,X.Bietal.,“Deepseek-r1:Incentivizingreasoningcapability
in llms via reinforcement learning,” arXiv preprint arXiv:2501.12948,
2025.
[50] “Using deepseek r1 for rag: Do’s and don’ts,”
https://blog.skypilot.co/deepseek-rag/,2025.
[51] Y.Qing,Q.Yin,X.Deng,Y.Chen,Z.Liu,K.Sun,K.Xu,J.Zhang,and
Q.Li,“Low-qualitytrainingdataonly?arobustframeworkfordetecting
encryptedmaliciousnetworktraffic,”inProceedingsofthe31stNetwork
andDistributedSystemSecuritySymposium(NDSS). InternetSociety,
2024,pp.1–17.
[52] S.T.Jan,Q.Hao,T.Hu,J.Pu,S.Oswal,G.Wang,andB.Viswanath,
“Throwing darts in the dark? detecting bots with limited data using
neuraldataaugmentation,”inProceedingsofthe41stIEEESymposium
onSecurityandPrivacy(SP). IEEE,2020,pp.1190–1206.
[53] S.Z.ElMestari,G.Lenzini,andH.Demirci,“Preservingdataprivacyin
machinelearningsystems,”Computers&Security,vol.137,p.103605,
2024.

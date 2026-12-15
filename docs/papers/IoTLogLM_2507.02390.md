> 원본: IoTLogLM_2507.02390.pdf, 변환: markitdown, 2026-12-13

EVALUATING LANGUAGE MODELS FOR THREAT DETECTION IN
IOT SECURITY LOGS
JorgeJ.Tejero-Fernández AlfonsoSánchez-Macián
GMV UniversidadCarlosIIIdeMadrid
C.deIsaacNewton,11 AvdadelaUniversidad30
TresCantos,Madrid,Spain Leganés,Madrid,Spain
, alfonsan@it.uc3m.es,
September10,2025
ABSTRACT
Loganalysisisarelevantresearchfieldincybersecurityastheycanprovideasourceofinformation
for the detection of threats to networks and systems. This paper presents a pipeline to use fine-
tunedLargeLanguageModels(LLMs)foranomalydetectionandmitigationrecommendationusing
IoTsecuritylogs. Utilizingclassicalmachinelearningclassifiersasabaseline,threeopen-source
LLMsarecomparedforbinaryandmulticlassanomalydetection,withthreestrategies: zero-shot,
few-shotpromptingandfine-tuningusinganIoTdataset. LLMsgivebetterresultsonmulti-class
attackclassificationthanthecorrespondingbaselinemodels. BymappingdetectedthreatstoMITRE
CAPEC, defining a set of IoT-specific mitigation actions, and fine-tuning the models with those
actions,themodelsareabletoprovideacombineddetectionandrecommendationguidance.
Keywords Largelanguagemodels,InternetofThings,Logs,Threatdetection,fine-tuning
1 Introduction
Anomalydetectionhaslongbeenafundamentaltechniqueforidentifyingthreatsincybersecurity. Initially, threat
detectionreliedonstaticrulesorexpert-definedsignatures,whichwerealimitationbecauseitonlydetectedpreviously
knownevents. Overtime,asattacksbecamemoresophisticatedandenvironmentsmorevariable,heuristictechniques,
specificallythosebasedonMachineLearning(ML),wereadopted. Thesemethodscanidentifybothknownthreats
withoutexplicitrulesandnewthreatsthathavenotyetbeenobserved. Someofthebest-knownapproachesinclude
PrincipalComponentAnalysis(PCA)[1],IsolationForest[2],andSupportVectorMachine(SVM)[3],allofwhich
weresuccessfullyappliedinenvironmentswithstructured,balanced,andstabledata.
However,thesemethodsexhibitsignificantlimitationswhenappliedtounstructured,sequential,andevolvingdata
streamslikesystemlogs.
Loganalysisisahighlyrelevantresearchfieldincybersecurity. Logs,especiallyinthecontextoftheIoT,aregenerated
inmassivevolumesbyheterogeneousdevicesandfrequentlychangingsoftwareversions,posingchallengesforparsing
andfeatureextraction.
Logsremainacornerstoneofmoderncomputingsystems. Theyarecriticalforsystemmonitoring,debugging,and
security auditing, since they record system state and offer valuable insights into performance and potential issues,
includingsecurityincidents[4]. Consequently,theyareakeyinformationsourceinSecurityOperationCenters(SOCs),
whereloganalysisenablesalertprioritization,threatdetection,andreductionofmanualworkload.
However,logsposemajorchallengesduetotheirvariability,highdimensionality,largevolume,andcomplexstructure
[4,5]. Recentstudieshaveintroducedtheconceptoflogdriftorloginstability,whichdescribeshowpreviouslytrained
detectionmodelsloseaccuracywhenlogformatsorsemanticstructureschange[6]. Thisissueisespeciallycriticalin
IoT,wheredevicesmaybefrequentlyupdatedorreconfigured,producingnewlogpatternsthatwerenotpresentduring
initialtraining.
5202
luJ
3
]RC.sc[
1v09320.7052:viXra

APREPRINT-SEPTEMBER10,2025
Thesecharacteristicsmaketraditionalapproachesinfeasibleandhavedriveninvestigationintomoreadaptivesolutions.
AmongtheseistheuseofLLMstointerpreteventsequenceswithoutrequiringtransformation, providingaricher
understandingofcontext(e.g. [7]). EffectiveArtificialIntelligence(AI)basedthreatdetectionrequirestheavailability
ofheterogeneousdatasetstotrainthemodels. Fortunately,anumberofthem,includinglabeledIoTlogs,havebeen
providedindifferentstudies(e.g. [8],[9]).
Themaincontributionsofthisworkareasfollows:
1. Traditional ML models are compared to up-to-date open source LLMs for the detection of threats in IoT
securitylogsextractedfromadatasetcontainingbothnormalandmalwaretraffic.Thecomparisonisperformed
forbinary(threatvs. nothreat)andmulticlassclassification(typeofattack).
2. MLmodeltrainingandLLMfine-tuningareperformedonasmallsubsetofdatafromthesamedatasetto
checktheperformanceunderdata-scarceconditions.
3. ForLLMs,fine-tuningiscomparedagainstzero-shotandfew-shotprompting.
4. Amethodisproposedtoincludemitigationrecommendationsintotheresponsesgeneratedbythefine-tuned
LLM.
2 Background
BeforetheadventofTransformer-basedarchitectures,variousmachinelearningapproacheswereevaluatedforanomaly
detection in logs. Classical models such as PCA, Isolation Forest, and SVM, though effective on simple datasets,
exhibitedsignificantlimitationswithlongsequences,non-standardstructures,orshiftsinlogpatterns. Forinstance,
PCAachievedanF1-scoreofonly0.08ontheHDFSdataset[4]. Similarly,SVM’sperformance[10]felltoanF1-score
of0.46comparedto0.9999fortheCLDTLogmodelontheBGLdataset,whichusedBERT.TheCLDTLogtrainingand
predictionarchitectureemploysBERTtrainedwithacombinationofTripletLossandFocalLosstodetectanomalies
withoutparsing. Thisiswhyclassicalmodelsfailedtocapturetemporalrelationshipsorcontextualpatterns,which
limitstheirapplicabilitytosequential,unstructuredlogs.
Theselimitationsledtotheemergenceofmodelscapableofrepresentingsequentialandsemanticrelationships,such
as LogBERT[11]. Proposed in 2021 , LogBERT was one of the first models to apply BERT-style architectures to
loganalysis. Themodelemploysabidirectionalencodertrainedviatwoself-supervisedtasks: MLKP(MaskedLog
Key Prediction) and VHM (Volume of Hypersphere Minimization). The first enables the model to learn semantic
dependencieswithinlogsequenceswithoutrequiringlabels,whilethesecondforcesrepresentationsofnormalsequences
toclusterintheembeddingspace,therebyfacilitatingthedetectionofanomalousdeviations.
LogBERTmanagedtooutperformmodelssuchasDeepLog[12]andLogAnomaly[13],especiallyonlargedatasets
like BGL and Thunderbird, which are widely used in the literature [14]. This has made it a common reference in
subsequentworkssuchasLogGPT[4]orCLDTLog[10],whichextenditsapproachtowardmoreadvancedgenerative
ormultitaskarchitectures.
However, as previously pointed out, logs present limitations and one of the greatest challenges in log analysis is
structuralvariabilityover time. Logsconstantly evolvedue to softwareupdates, configuration changes, or system
upgrades,causingwhatisknownasloginstabilityorlogdrift. Thisphenomenonmeansthatmodelstrainedononelog
formatoftenfailorgeneratemanyfalsepositiveswhenformatsorsemanticstructureschange.
Thisproblemhasbeenwidelystudied. Hadadietal.[15]introducedtheADULframework(AnomalyDetectionon
UnstableLogs),evaluatingbothclassicalmodelsandLLMsagainstvariouslogmodificationssuchaseventdeletion,
duplication, or reordering. Their results show that fine-tuned GPT-3 models maintain strong performance, while
traditionaltechniquesandLLMsinzero-shotsettingssufferdrasticallyunderminorstructuralchanges.
TheLOGEVOL-Hadoop[5]benchmarkassessestheimpactofrealsoftwareversionchanges(Hadoop2vs. Hadoop3),
demonstratingthatmodelstrainedononeversiondonotgeneralizewelltoanother. Cuietal. intheirLogEvalstudy[5]
highlightthatthislackofgeneralizationisamajorweakness,especiallywhenparsingfailsorthevocabularychanges.
TheyalsonotethatmanyLLMshallucinatewhenlogsdiffersignificantlyfromtrainingdata.
A systematic review [6] identified log instability as a key unresolved challenge in applying LLMs to logs. They
emphasizethatfine-tunedmodelsoftenrequirefrequentretraining,whichisimpracticalindynamicIoTenvironments.
Thisstructuraldrifthasspurredthedevelopmentofmorerobust,adaptivemethodscapableofreasoningaboutunseen
inputs,vitalforIoTsystems’heterogeneous,rapidlychanginglandscapes.
2

APREPRINT-SEPTEMBER10,2025
ArecentstudybyBalanetal.[16]reinforcesthegrowinginterestintheuseoffine-tunedLLMsforsecuritytasks.
TheauthorscompareLLaMA2,Mistral,andMixtralagainst18traditionalmachinelearningalgorithmsformalware
detectionbasedonAPIcalllogs. Theirresultsshowthatfine-tunedLLMsachievehighergeneralizationandrecall.
However,theyalsopointoutsignificantdrawbacks,includinghighinferencetimesandmemoryusage,whichhinder
real-timedeployment. Instead,theauthorssuggestthesemodelsaremoresuitableforadvancedanalysislayerssuchas
sandboxesorEDR/XDRplatforms.
These findings highlight both the promise and the practical trade-offs of deploying LLM-based detection systems,
especiallyinresource-constrainedenvironmentslikeIoT.
2.1 DatasetsinIoTEnvironments
Developing and evaluating anomaly detection models for logs requires datasets that reflect real-world complexity,
variability,andcharacteristics. InIoT,wheredevicesgeneratemassivedatavolumes,datasetsmustincludebenignand
malicioustrafficaswellasdiverseattacktypesandstructuressuitableforautomatedanalysisbylanguagemodels.
KeypubliclyavailabledatasetsincludeTON-IoT[8],whichfocusesonnetworktrafficandtelemetryfromsimulated
smarthomeandsmartcityenvironments;thoughversatile,itcentersonsensordata,limitingitsutilityfortextuallog
analysis. Bot-IoT[9]iswidelyusedforbotnetanddenial-of-serviceattackdetectionbutsuffersfromsignificantclass
imbalance.
IoT-23 [17] provides real and simulated network flows from IoT devices but lacks multiclass labels, complicating
complexclassificationschemes.
TheCICIoTdatasets[18]covervariousattackscenariosbutarefragmentedandununifiedacrosssubsets.
Inindustrialsettings,RT-IoT2022[19]offershigh-qualitydatafromreal-timedevicesandnetworksbutwithlimited
volumeandattackcoverage.
Finally,theEdge-IIoTsetdataset[20]wasspecificallydesignedtorealisticallyrepresentIoTandIIoTscenarios. It
containsover20millionlabeledsamplesgeneratedviaamultilayerinfrastructure,encompassingdiverseattacks,real
sensors,andindustrialprotocols,offeringarobustfoundationforbothtraditionalmachinelearningandlargelanguage
modelapproaches.
2.2 LLMsforLog-BasedThreatDetection
Earlyexplorationsforusinglanguagemodelsforlog-basedthreatdetectionconsistedinapplyingpromptengineering
withoutretraining,usingzero-shotandfew-shotlearning. Hadadietal. evaluatedGPT-4onunstablelogs[15],achieving
azero-shotF1-scoreof0.45andimprovingto0.93infew-shotsettings. Thisworkexposedzero-shotlimitationswhen
logscontainunseenstructures.
Inasimilarapproach,theLogEvalbenchmark[5]assessed18LLMsontaskslikeparsing,anomalydetection,fault
diagnosis, and log summarization. Few-shot methods improved parsing and diagnosis (F1 > 0.9) but introduced
overfittingandrepetitioninanomalydetection;zero-shotremainedmorestableforthattask.
Guastallaetal. appliedfew-shotpromptingtodetectDDoSattacksinIoTenvironments,achieving0.7accuracywithout
fine-tuning[21]. Whilepromising,resultsdependheavilyonpromptdesignandcontextquality.
Aspromptingalonewasinsufficientforreliabledetection,especiallyonunstableorimbalancedlogs,researchshifted
tofine-tuningLLMswithdomain-specificlabeledexamples,boostingaccuracywithoutmanualpromptengineering.
HackMentor[22]appliedLow-RankAdaptation(LoRA)[23]tofine-tuneLLaMAandVicunamodelsforcybersecurity
tasks. HackMentormodelsachieved10–25%improvementsoverbasemodels,matchingChatGPTperformancewhile
enablingofflinedeployment,lowercost,andbetterdatacontrol.
SecurityBERT[7],alightweightBERT-basedmodeloptimizedforCPU-onlyIoT/IIoTenvironments,achieved98.2%
accuracyontheEdge-IIoTsetdataset,outperformingmorecomplexalternativesanddemonstratingfeasibilityforIoT
deployment.
LLM4ITD[24]focusedoninsiderthreatdetectioninuserlogs,combiningcustompromptgenerationfromuserbehavior
withLoRAfine-tuning. LLaMA-7BmodelsreachedAUCsabove0.99.
AnotherworkproposedCyberLLMs[25],foundationalmodelstrainedfromscratchonlyoncybersecuritylogs. These
JSON-structuredmodelsoutperformedgeneralistLLMsinthreatsimulation,syntheticloggeneration,andanomaly
detectioninrealSOCpipelines,showingthatwell-trainedsmallerarchitecturescancompeteatlowercost.
3

APREPRINT-SEPTEMBER10,2025
Beyondpromptingandfine-tuning,severalworksintroducedadvancedmethodsforanomalydetection,particularly
underlimitedsupervision,classimbalance,orhighstructuralvariability.
CLDTLog[10]combinescontrastivelearning(TripletLoss)withFocalLossinaBERTsetup,improvingrepresentation
learning and handling imbalanced classes. It achieved F1-scores of 0.9971 on HDFS and 0.9999 on BGL, vastly
outperformingcomparativemethods. Evenwithonly1%ofBGL’strainingdata,itreachedanF1of0.9993,showing
stronggeneralization.
LogGPT[4]usesreinforcementlearning(PPO)tooptimizeTop-Krewardmetrics,aligningtrainingwithanomaly
detectiongoals. ItachievedF1>0.98onThunderbirdand 0.90onHDFS.
TheLLM4Secpipeline[26]fine-tunesvariousLLMs(BERT,RoBERTa,GPT-2,GPT-Neo)forbinarylogclassification,
findingDistilRoBERTaachievesanaverageF1-scoreof0.998acrosssixdatasets.
Parserless architectures, such as Ithy Labs’ model[27], process logs without predefined templates, using LLMs as
flexibleparsersandPydanticforstructuralvalidation—streamliningreal-timelogingestionandreliablealertgeneration.
MSIVD[28](MultitaskSelf-InstructedVulnerabilityDetection)integratesvulnerabilitydetection,textualexplanation,
anderrorlocalizationviadialogue-styletrainingandalightweightGraphNeuralNetworkfordataflowanalysis.
Finally, RedChronos [29] integrates multiple LLMs in real SOCs, combining predictions via weighted voting and
semanticallyguidedpromptevolution. Itreducedmanualanalysisby90%andachievedrecallupto0.99onCERT5.2
benchmarks.
2.3 LLMsforMitigationGeneration
While anomaly detection is crucial, effective defense also requires contextual response recommendations. Most
reviewedworksfocussolelyondetection,leavingresponseautomationunderexplored.
LogPrécis[30]usesBERTandCodeBERTtoanalyzehoneypotshellsessionsandclassifyMITREATT&CKTTPs
withanF1-scoreof0.85. However,detectingatacticdoesnotguaranteeunderstandingtheintentionoftheattackeror
generatingcorrectiveactions. E.g. twopersistenceactionsmayrequiredifferentmitigationsdependingonthetechnical
context.
O’Brien[31]evaluatedChatGPT,Claude3,andLLaMA3.1onCTIphrasetaggingthroughzero-shotandfew-shot
prompting,findingperfectrecallbutonlyaround0.5precision,indicatinghighcoveragebutsignificantambiguity.
Zhangetal. [32]confirmedthat,despiteadvancesinclassification,vulnerabilitydetection,andCTIgeneration,incident
responseautomationremainsanopenchallengeduetothelackofsystemsabletoprovideappropriatemitigations.
TheCAPECframework[33]offersacatalogofattackpatternsandassociatedcountermeasures,butrecommendations
aregenericandnotadaptedtoresource-constrained,interoperability-limitedIoTcontexts.
3 Methodology
Inthissection,themethodologyfollowedinthisworkisdescribed,detailingthedatasetused,thedatacollectionand
preprocessingprocess,theimplementedarchitectures,andthemitigationgenerationtask.
TheproposedmethodologyisdesignedtoevaluatethepotentialofLLMsbycomparingtheirperformanceagainstML
models,usingaworkfloworganizedintodifferentconsecutivephases. Figure1describesthemethodologyused,where
thefollowingstepsarefollowedafterselectingthedataset:
1. DatasetPreprocessing: cleaning,featureselection,encoding,andnormalization.
2. LLMClassifier: LLMmodelsareusedbyapplyingzero-shot,few-shot,andfine-tuningstrategies,visualizing
howthelatterimprovesresults. Additionally,MLmodelsaresetupasacomparativebaseline.
3. MitigationGenerator:Receivestheattacktypelabelsfromthedatasettogetherwiththeassociatedmitigations
fromtheMitreCAPECframework,andgeneratesaspecificsetofmitigationsforIoT.
4. AdditionalFine-tuning: ThespecificmitigationsproposedforIoTarepassedtotheLLMsforfine-tuning,so
thatforeachtypeofdetectedattack,themodelcangenerateaseriesofassociatedmitigations.
5. Attack classification with mitigation generation: The LLM models identify the type of attack present
inthelogsandsubsequentlygeneratetailoredmitigationstrategiesforeachattack,specificallyadaptedto
IoT environments. This integrated process of classification and response generation constitutes the core
contributionofthiswork.
4

APREPRINT-SEPTEMBER10,2025
6. Evaluation: Withtwoparts,1)evaluationofthegenericLLMandMLmodelsthroughclassificationmetrics
(Confusion Matrix, Accuracy, Precision, Recall, and F1-score), and 2) calculating quality metrics for the
generationofmitigations(CosineSimilarity,ROUGE).
Figure1: MethodologytoevaluatethepotentialofMLandLLMforthreatdetection
3.1 Datasetselectionandpreprocessing
Amongthedifferentoptions,theEdge-IIoTsetdatasetwasselectedforitsalignmentwiththeobjectivesofthiswork.
Thisdatasetwasdevelopedinatestingenvironmentdistributedacrosssevenlayers(cloud,edge,fog,blockchain,SDN,
NFV,andIoT/IIoTperception),usingrealdevicesandsimulatingbothbenignandmalicioustrafficusingspecifictools
foreachtypeofattack.
Furthermore,thedatasetwasprocessedbyitsauthorswithdifferenttools,extractingmorethan60featuresthatcombine
networkinformation,logs,protocoltrafficandsystemmetadata. AvailableinCSVandPCAPformatsandcontaining
structured textual records, it is particularly well-suited for use in language models without the need for complex
transformationprocesses.
Table1showsthedatasetdistribution,whichincludesfourteenwell-definedattackclasses,withlabelsforbothbinary
(attack_label)andmulti-class(attack_type)classification.Themaindisadvantageisthatsomeclassesareimbalanced.
Thedatapreprocessingwasdesignedwiththegoalofpreparingthedatasetforuseinbothtraditionalmachinelearning
modelsandfordirectintegrationintolanguagemodelarchitectures.
Thefollowingstageswereapplied:
1. Datacleaning: removalofrecordswithinvalidvalues,removalofduplicates,anddiscardingirrelevantfields.
2. Featureselection: usingarandomforestclassifier,therelativeimportanceofeachattributewasevaluated.
InTable2,thesevenmostrepresentativevariablesareselected,alongwiththeirdescriptionandimportance.
Theywereusedasinputforboththebinaryandthemulticlassclassificationmodels.
3. Encodingandnormalization: Categoricalvariablesweretransformedusingone-hotencoding,andnumerical
variableswerenormalizedusingStandardScaler,withzeromeanandunitvariance.
4. Datasetsplit: Thedatasetwasdividedformodeltraining.
5

APREPRINT-SEPTEMBER10,2025
Table1: ClassdistributionintheEdge-IIoTsetdataset
Class Numberofrecords
Normal 11,223,940
Backdoorattack 24,862
DDoS_HTTPattack 229,022
DDoS_ICMPattack 2,914,354
DDoS_TCPattack 2,020,120
DDoS_UDPattack 3,201,626
Fingerprintingattack 1,001
MITMattack 1,229
Passwordattack 1,053,385
PortScanningattack 22,564
Ransomwareattack 10,925
SQLInjectionattack 51,203
Uploadingattack 37,634
VulnerabilityScannerattack 145,869
XSSattack 15,915
Total 20,952,648
Table2: MostrelevantfeaturesselectedusingRandomForest
Feature Prot. Description Imp.
dns.qry.name.len DNS Lengthofthequerieddomainname 0.2058
mqtt.protoname MQTT Nameoftheprotocolused 0.1388
mqtt.msg MQTT Rawmessagetransmitted 0.1097
mqtt.topic MQTT Topicofthepublished/subscribedmessage 0.1014
mqtt.conack.flags MQTT Connectionacknowledgmentflags 0.0956
tcp.options TCP TCPheaderoptions 0.0817
tcp.dstport TCP Destinationportofthepacket 0.0557
3.2 LLMclassifier
Three widely used and accessible open-source LLMs were selected, available through the Hugging Face platform
[34]. All of them were loaded and adapted using the Unsloth library [35], which allows efficient fine-tuning in
resource-constrainedenvironments. Theselectedmodelswere:
• DeepSeek-R1[36]: AmodelbasedontheLLaMAarchitecture,whichhasrecentlygainedattentionforits
computationalefficiency.
• LLaMA3.2[37]: AlightweightmodeldevelopedbyMetaAI,usedtoevaluatetheefficiencyandaccuracyof
smallermodelsinspecifictasks.
• Qwen2.5[38]: AmodelbyAlibaba,withagoodbalancebetweensizeandperformance,particularlyrobustin
classificationandreasoningtasks.
Eachmodelwasevaluatedunderthreeusagestrategies:
1. Zero-shot: directinferencewithoutadditionaltrainingorexamples.
2. Few-shot: incorporationofrepresentativeexampleswithintheprompttoguidethepredictionthroughcontex-
tuallearning.
3. Fine-tuning: supervisedtrainingonasubsetofthedatasetininstructformat,allowingthemodeltobeadapted
forpreciseclassificationoftheattacktype.
Asacomparativebaseline,severalclassicalmachinelearningalgorithmsweretrained: RandomForest,XGBoost,MLP,
andLightGBM.AllofthemusedasinputthesevenmostrepresentativefeaturespreviouslyselectedusingRandom
Forest. Thesemodelswereevaluatedinbinaryclassificationtasksandmulticlassclassificationtasks(identifyingthe
specifictypeofattack),thusallowingthecomparisonwiththeperformanceoftheproposedLLMmodels.
6

APREPRINT-SEPTEMBER10,2025
3.3 Mitigationgeneration
Inadditiontotheclassificationtask,amodulewasimplementedforgeneratingspecificmitigationsbyattacktype,
usingtheDeepseekmodel. Thischoicewasmadebecauseitwasthemodelthatachievedthebestresults,aswillbe
shownlater.
Forthegenerationofmitigations,theMITRECAPECframework [33]wasused,whichprovidesgeneraldescriptions
andcountermeasuresassociatedwithwidelyrecognizedattackpatterns. Eachattacklabelinthedatasetwasmanually
mappedtoitscorrespondingCAPECpattern,asshowninTable3.
Table3: MappingofEdge-IIoTsetdatasetattackswithCAPECpatterns
| Attacklabel(Edge-IIoTset) | CAPECID   | CAPECpatternname              |     |     |
| ------------------------- | --------- | ----------------------------- | --- | --- |
| DDoS_UDP                  | CAPEC-486 | UDPFlood                      |     |     |
| DDoS_ICMP                 | CAPEC-487 | ICMPFlood                     |     |     |
| SQL_injection             | CAPEC-66  | SQLInjection                  |     |     |
| DDoS_TCP                  | CAPEC-482 | TCPFlood                      |     |     |
| Vulnerability_scanner     | CAPEC-310 | ScanningforVulnerableSoftware |     |     |
| Password                  | CAPEC-49  | PasswordBruteForce            |     |     |
| DDoS_HTTP                 | CAPEC-488 | HTTPFlood                     |     |     |
| Uploading                 | CAPEC-242 | CodeInjection                 |     |     |
| Backdoor                  | CAPEC-523 | MaliciousSoftwareImplanted    |     |     |
| Port_Scanning             | CAPEC-300 | PortScanning                  |     |     |
| XSS                       | CAPEC-63  | CrossSiteScripting(XSS)       |     |     |
| Ransomware                | CAPEC-542 | TargetedMalware               |     |     |
| Fingerprinting            | CAPEC-224 | Fingerprinting                |     |     |
| MITM                      | CAPEC-94  | Man-In-The-MiddleAttack       |     |     |
Basedonthesegeneraldefinitions,adaptivepromptsweredesignedtotransformgenericmitigationsintorecommenda-
tionsspecifictotheIoTenvironment.
Theserecommendationswerethenusedforadditionalfine-tuning,withtheaimofimprovingthecoherence,precision,
andpracticalusefulnessofthemitigation-generatingmodel. Thuswiththisconfigurationthefine-tunedmodelwillnot
onlyprovideaclassificationfortheattack,butalsoasetofrecommendations.
4 Experiments
Thissectionintroducestheenvironmentusedfortheexperiments,theimplementationandconfigurationparameters.
4.1 Infrastructure,dataprocessingandmetrics
Theinfrastructureusedfortheprojectconsistedinaworkstationwitha8GBNVIDIARTX4060GPU,withthecode
implementedinPythonlanguageandusingdifferentopensourceAIlibraries. Thecodefortheprojectisavailable
atGithub1. DuetolimitationsderivedfromtheGPU,theexperimentswereexecutedwithasubsetofentriesfrom
thedataset. Additionally,RandomForestwasusedtoreducedimensionalityandenableintegrationwithlightweight
modelsandLLMswithoutcompromisingperformance.
The dataset was divided into three subsets: training, validation, and testing, assigning 70% of the samples to the
trainingsetand15%toeachofthevalidationandtestingsets. Additionally,forthemulticlassclassificationtask,two
configurationswereused: onewithalargernumberofsamplesandanotherreducedversion,withthegoalofcomparing
modelperformanceunderdifferentdatasetsizes. ThefulldistributionofsamplesforeachtaskisshowninTable4.
Table4: Numberofsamplesinthetraining,validation,andtestsets.
| Task                 | Training   | Validation | Test       | Total  |
| -------------------- | ---------- | ---------- | ---------- | ------ |
| Binaryclassification | 8,400(70%) | 1,800(15%) | 1,800(15%) | 12,000 |
Multiclassclassification(full) 10,500(70%) 2,250(15%) 2,250(15%) 15,000
Multiclassclassification(reduced) 5,250(70%) 1,125(15%) 1,125(15%) 7,500
1https://github.com/Jorge-Tejero-Fdez/ThreatLogLLM/
7

APREPRINT-SEPTEMBER10,2025
ThemetricsusedtocomparetheLLM/MLclassificationareaccuracy,precision,recall,f1-scoreandtheconfusion
matrix.
Theevaluationofthegeneratedmitigationscannotbeperformedusingtheclassificationmetricsexplainedearlier,asit
involvestextgeneration,andsmallerrorssuchastheomissionoralterationofwordswoulddrasticallyaffecttheresults.
Forthisreason,specificmetricsaimedatevaluatingsemanticsimilarityandtextualoverlaphavebeenemployed,which
aredescribedbelow:
• CosineSimilaritybetweentheembeddingsofthegeneratedmitigationsandthemitigationsexpectedbythe
pre-trainedmodel. Avaluecloseto1impliesahighsemanticsimilaritybetweenthegeneratedmitigationand
theexpectedreference.
• ROUGE-Lmeasurestheoverlapofwordsequencesbetweenthegeneratedmitigationandtheexpectedone,
basedontheLongestCommonSubsequence(LCS).AhighROUGE-Lvalueindicatesthatthegenerated
mitigationmaintainsahighdegreeoftextualmatchwiththeexpectedmitigation.
4.2 Binaryandmulti-classclassification
Aspreviouslypointedout,classicMLmodelswereusedasbaselinereferencestocomparetheresultsobtainedfrom
LLMmodels. TheclassicmodelsusedinthisphasewereRandomForest,XGBoost,MLP,andLightGBM.Allof
themwereusedwiththeirbasichyperparameters,detailedinTable5,astheirmaingoalwastoserveasacomparative
baseline. Thesamplesusedasinputincludedthesevenpreviouslyselectedfeatures,afterbeingnormalizedandencoded
usingstandardpreprocessingtechniques.
Table5: HyperparametersusedintheMLclassificationmodels.
Model Hyperparameters
RandomForest n_estimators=200,max_depth=none
XGBoost n_estimators = 100, max_depth = 6, learning_rate = 0.1, subsample = 0.8,
colsample_bytree=0.8,random_state=42,eval_metric=logloss(binary)
/mlogloss(multi-class)
LightGBM n_estimators = 300, max_depth = -1, learning_rate = 0.05, num_leaves
= 50, min_data_in_leaf = 10, subsample = 0.7, colsample_bytree = 0.7,
class_weight=balanced,random_state=42
MLP Architecturewith3denselayers(input → 256 → 128 → 64 → output),activation
functionReLU,BatchNorm1daftereachhiddenlayer,Dropout=0.3,optimizerAdam,
learning_rate=0.001,batch_size=64,numberofepochs=100
Threelargelanguagemodels(LLMs)wereevaluatedusingtheUnslothlibrary[35]andtheHuggingFaceplatform[34].
Themodelsusedwere:
• DeepSeek-R1-Distill-Llama-8B2(unsloth/DeepSeek-R1-Distill-Llama-8B)
• Qwen2.57BInstruct3(unsloth/Qwen2.5-7B-Instruct-bnb-4bit)
• LLaMA3.23B4(unsloth/Llama-3.2-3B-unsloth-bnb-4bit)
Twoclassificationtaskswereevaluated: abinarytask(detectionofmalicioustrafficversusbenign)andamulti-class
task(specificidentificationofthetypeofattackamongthe14availableclasses).
FortheLLMs,threedifferentstrategieswereappliedforeachclassificationtask: zero-shot,few-shot,andfine-tuning.
Specificpromptsweredesignedforbinaryandmulti-classclassificationforeachofthethreestrategiesmentioned
earlier,usingthevaluesofthesevenselectedfeatures,structuredastextinnaturallanguage. Inthecaseoffine-tuning,
adatasetininstructformatwasconstructed,whereeachsampleincludedaninstructionbasedonthetrafficloganda
binaryresponseasthelabel.
InordertocomparetherealperformanceofeachLLMmodelfairly,thesamehyperparameterconfigurationwasused
ineachofthethreestrategies(zero-shot,few-shot,andfine-tuning)appliedtotheDeepSeek,LLaMA3.2,andQwen
2https://huggingface.co/unsloth/DeepSeek-R1-Distill-Llama-8B
3https://huggingface.co/unsloth/Qwen2.5-7B-Instruct-bnb-4bit
4https://huggingface.co/unsloth/Llama-3.2-3B-unsloth-bnb-4bit
8

APREPRINT-SEPTEMBER10,2025
2.5models. Thisensuredthatthedifferencesobservedintheresultscouldbeattributedtothemodel’sbehaviorandnot
toexternalfactorssuchastrainingconfigurationorinput/outputsize.
Table6showsthehyperparametersusedinthebinaryclassificationtaskforthe3LLMs. Sincetheexpectedresponse
wasabinaryvalue(AttackorNormal),smallervaluesformax_new_tokensandfewertrainingstepswereusedduring
fine-tuning.
Table6: Hyperparametersusedforbinaryclassification
Strategy Hyperparametersandconfiguration
Zero-shot max_seq_length=2048,dtype=None,load_in_4bit=True. Modelloadedin
inferencemodewithUnsloth.
Few-shot Same loading parameters as in zero-shot. Generation with max_new_tokens = 3,
usinguse_cache = True. Decodingwithbatch_decode.
Fine-tuning max_seq_length=2048,load_in_4bit=True
LoRA config: r = 16, lora_alpha = 16, lora_dropout = 0,
target_modules=[AttentionprojectionsandFFNlayers]
TrainingArguments: batch_size = 2, gradient_accumulation_steps = 4,
learning_rate = 2e-4, max_steps = 500, warmup_steps = 5, weight_decay
= 0.01, fp16/bf16 depending on availability, optim = adamw_8bit. Evaluation
strategiesandsavingeveryNsteps,withearly stoppingafter3evaluationswithout
improvement.
Table7summarizesthehyperparametersusedinthemulti-classclassificationtask. Sincethemodelhadtoidentifyone
ofthefourteentypesofattacksoranormalone,alongerinputsequencewasusedinfew-shot(max_seq_length)and
ahighernumberofstepsduringfine-tuning(max_steps)topromotethelearningoftheclassspace.
Table7: Hyperparametersusedformulti-classclassification
Strategy Hyperparametersandconfiguration
Zero-shot max_seq_length=2048,dtype=None,load_in_4bit=True. Modelloadedwith
FastLanguageModel.from_pretrainedusingUnsloth.
Few-shot Sameloadingparametersasinzero-shot. Generationwithmax_new_tokens=100
to allow responses with full attack class names. Using use_cache = True and
decondingwithbatch_decode.
Fine-tuning max_seq_length=2048,load_in_4bit=True
LoRA config: r = 16, lora_alpha = 16, lora_dropout = 0,
target_modules=[AttentionprojectionsandFFNlayers]
TrainingArguments: batch_size = 2, gradient_accumulation_steps = 4,
learning_rate = 2e-4, max_steps = 1000, warmup_steps = 5, weight_decay
= 0.01. fp16/bf16 depending on availability, optim = adamw_8bit. Evaluation
strategiesandsavingeveryNstep,withearly stoppingafter3evaluationswithout
improvement.
4.3 Addingmitigationactionstothemodels
Forthegenerationofmitigationactions,amappingwascreatedbetweentheattacksintheEdge-IIoTsetdatasetand
theattackpatternsfromtheCAPECframeworkasexplainedinprevioussections. Basedonthismapping,theattack
identifiers and descriptions were combined with the general mitigations provided by CAPEC. After cleaning the
descriptions,instructionalpromptswerestructured,requestingaspecificmitigationadaptedtoIoTenvironments.
ThegenerationwascarriedoutusingtheDeepSeek-R1-Distill-Llama-8Bmodel5 ininferencemode,loadedviathe
FastLanguageModelutilityfromUnsloth,withamaximumsequencelengthof2048tokensand4-bitloadingtooptimize
resource usage. The generation configuration employed temperature = 0.7, top_p = 0.9, do_sample = True,
max_new_tokens=200,andrepetition_penalty =1.1,withtheaimofobtainingvariedbutcoherentresponses.
5https://huggingface.co/unsloth/DeepSeek-R1-Distill-Llama-8B
9

APREPRINT-SEPTEMBER10,2025
Each prompt was constructed with a standardized format that included the attack type, its definition, and general
mitigationsfromtheCAPECframework,aswellasanexecutioncontextinIoTenvironments.
The generated responses were stored in a list, processed to eliminate formatting errors, style inconsistencies, and
linguisticnoise. Thesesamplesconstitutedthefinalsetusedforthesupervisedfine-tuningofthespecificmitigation
generationtask.
Thefine-tuningwasperformedusingthethreeLLMmodelsemployedinprevioustasks. Inthiscase,themodelnotonly
hadtoidentifythetypeofattackbutalsoproposemitigationsdirectly. Toensureconsistencyintheexperiments,the
samehyperparametersusedinclassificationweremaintained,althoughthevalueofmax_new_tokenswasincreased
toallowthegenerationofmultiplelinesofoutput.
5 Results
5.1 Binaryclassification
Allclassicmachinelearningmodels,suchasRandomForestandXGBoost,achievedperfectperformanceinthebinary
classificationtask,withvaluesof100%inallevaluatedmetrics. Thisresultsuggeststhatthedatasethassufficiently
discriminativefeaturesbetweenclassesfortraditionalmodelstoachieveaclearseparation.
Inthezero-shotapproach,theresultsweresignificantlylowercomparedtothoseofthemachinelearningmodels. As
showninTable8,LLaMAachievedthebestoverallperformance(F1Score=0.4028),followedbyDeepSeekand
Qwen,whoseperformancewasclearlyinferior(F1Score=0.2819). Theseresultsreflectthedifficultyofthetaskwhen
themodelhasnotbeenadaptedtothedomainorexposedtosimilarexamplesbeforehand.
<!-- 변환 깨짐: 원본 p.10 표 8의 열 구분과 굵은 글씨 표기가 사라짐. 원본 참조 -->
Table8: BinaryclassificationresultswithLLMs
Model Accuracy F1Score Precision Recall
Zero-shot
DeepSeek 0.5100 0.3529 0.3620 0.5100
LLaMA 0.5139 textbf0.4028 0.4991 0.5139
Qwen 0.3878 0.2819 0.2471 0.3878
Few-shot
DeepSeek 0.6567 0.6564 0.6565 0.6567
LLaMA 0.4567 0.4542 0.4585 0.4567
Qwen 0.9078 0.9067 0.9214 0.9078
Inthefew-shotscenario,theperformanceofthemodelsimprovedsignificantlycomparedtozero-shot. Qwenclearly
stoodoutwithanF1Scoreof0.9067,demonstratingconsiderableabilitytogeneralizefromjustafewexamples,which
isquitesurprising. DeepSeekshowedintermediateperformance(F1=0.6564),whileLLaMAachievedlowerresults,
withmetricsveryclosetorandom(F1=0.4542). TheseresultsconfirmthesensitivityofLLMstothenumberand
qualityoftheexamplesprovided.
Similartotheresultsfromclassicmachinelearning,thethreeLLMmodelsevaluatedthroughfine-tuningalsoachieved
perfectperformanceinbinaryclassification. DeepSeek,LLaMA,andQwenachieved100%accuracyinallevaluated
metrics, which shows that once the models are adapted to the specific domain, they are capable of learning the
relationshipsinadeterministicmannerinthiscase.
5.2 Multi-classclassification
This section describes the performance of the models in the multi-class classification task. As shown in Table 9,
zero-shotandfew-shotstrategiesyieldverylimitedresults,withallmodelsachievingF1-scoresbelow0.07. Although
Qwenreachedthehighestaccuracyinzero-shotmode(6.6%),andDeepSeekperformedbestinfew-shot(F1of0.0665),
overallperformanceremainedfarfromacceptableforreal-worlddeployment.
Whenfine-tuningisapplied,theperformanceofLLMsimprovesdramaticallycomparedtozero-shotandfew-shot
modes. Table10showstheresultsusingfewertrainingsamples. Inthissetting,DeepSeekclearlyoutperformsallother
modelswithanF1-scoreof0.7479andprecisionabove80%. LLaMAalsodeliverscompetitiveresultsdespiteits
smallersize,whileQwenlagsbehindtheotherLLMs,althoughstillcomparabletotraditionalMLmodels.
Inthelargerdatasetscenario(Table11),DeepSeekmaintainsitsleadwithanF1-scoreof0.7154,followedclosely
byLLaMA.Interestingly,DeepSeekalsoperformswellwhentrainedonfewersamples,suggestingastrongabilityto
10

APREPRINT-SEPTEMBER10,2025
Table9: Multi-classclassificationresultsforLLMsinfewandzero-shotmodes.
|     | Model | Accuracy | F1Score | Precision Recall |
| --- | ----- | -------- | ------- | ---------------- |
Zero-shot
|     | DeepSeek | 0.0418 | 0.0065 | 0.0035 0.0418 |
| --- | -------- | ------ | ------ | ------------- |
|     | LLaMA    | 0.0200 | 0.0126 | 0.0095 0.0200 |
|     | Qwen     | 0.0662 | 0.0120 | 0.0066 0.0662 |
Few-shot
|     | DeepSeek | 0.0782 | 0.0665 | 0.0868 0.0782 |
| --- | -------- | ------ | ------ | ------------- |
|     | LLaMA    | 0.0071 | 0.0117 | 0.1229 0.0071 |
|     | Qwen     | 0.0142 | 0.0178 | 0.0966 0.0142 |
Table10: Multi-classclassificationresultsforMLandLLMsfine-tunedmodels(fewersamples).
|     | Model | Accuracy | F1Score | Precision Recall |
| --- | ----- | -------- | ------- | ---------------- |
MLmodels
|     | MLP      | 0.2373 | 0.1774 | 0.2658 0.2373 |
| --- | -------- | ------ | ------ | ------------- |
|     | XGBoost  | 0.5164 | 0.4987 | 0.6325 0.5164 |
|     | LightGBM | 0.5147 | 0.4942 | 0.6335 0.5147 |
|     | R.Forest | 0.4907 | 0.4554 | 0.5913 0.4907 |
LLMsfine-tuned
|     | DeepSeek | 0.7502 | 0.7479 | 0.8009 0.7502 |
| --- | -------- | ------ | ------ | ------------- |
|     | LLaMA    | 0.6942 | 0.6789 | 0.6776 0.6942 |
|     | Qwen     | 0.4756 | 0.4546 | 0.5974 0.4756 |
generalizeunderdata-constrainedconditions. TheperformanceoftheMLmodelsshowsminimalchangebetweenboth
scenarios,withXGBoostandLightGBMremainingthetopclassicalapproaches.
Table11: Multi-classclassificationresultsforMLandLLMsfine-tunedmodels(moresamples).
|     | Model | Accuracy | F1Score | Precision Recall |
| --- | ----- | -------- | ------- | ---------------- |
MLmodels
|     | MLP      | 0.2573 | 0.2018 | 0.3883 0.2573 |
| --- | -------- | ------ | ------ | ------------- |
|     | XGBoost  | 0.5191 | 0.4937 | 0.6314 0.5191 |
|     | LightGBM | 0.5160 | 0.4933 | 0.6188 0.5160 |
|     | R.Forest | 0.4787 | 0.4388 | 0.6286 0.4787 |
LLMsfine-tuned
|     | DeepSeek | 0.7320 | 0.7154 | 0.7573 0.7320 |
| --- | -------- | ------ | ------ | ------------- |
|     | LLaMA    | 0.7036 | 0.7048 | 0.7307 0.7036 |
|     | Qwen     | 0.5867 | 0.5940 | 0.6911 0.5867 |
Insummary,fine-tunedLLMsconsistentlyoutperformboththeirzero/few-shotcounterpartsandclassicalMLmodels
inmulti-classclassification. DeepSeekdemonstratesthebestoverallperformance,evenwhentrainedonfewersamples,
highlightingitsstronggeneralizationcapabilities. LLaMAalsoofferscompetitiveresultsgivenitssmallersize,making
itsuitableforconstrainedenvironments. Incontrast,traditionalMLmodelsshowlimitedimprovementwithincreased
data,confirmingtheadvantageoflanguagemodelswhenproperlyfine-tunedforIoTsecuritytasks.
| 5.3 DetailedComparison: | DeepSeekvs. | XGBoost |     |     |
| ----------------------- | ----------- | ------- | --- | --- |
TobetterassesstheeffectivenessofLLMsversustraditionalmodels,wecomparedthebest-performingclassicalmodel
(XGBoost)withthebestLLM(DeepSeek)undertwoevaluationsettings: imbalancedandbalancedsubsetsofthetest
data.
Imbalanced inference As shown in Table 12, DeepSeek achieved the highest overall performance, even when
trainedwithfewersamples. WhileXGBoostalsoperformedwell—likelyduetotheoverrepresentationoftheNormal
class—DeepSeekdemonstratedhigherF1-scoreandrecall,highlightingitsbettergeneralizationinmulticlassscenarios.
However,detailedper-classanalysis(Table13)revealedthatDeepSeekstruggledwithrareclassessuchasMiTMand
Fingerprinting,whichwerenearlyundetected.
11

APREPRINT-SEPTEMBER10,2025
Table12: Inferenceresultswithrandomlysampledimbalanceddata(21,000samples)
| Model    | Train. | samples | Accuracy | F1Score | Precision | Recall |
| -------- | ------ | ------- | -------- | ------- | --------- | ------ |
| XGBoost  |        | 10.5k   | 0.8667   | 0.8472  | 0.8553    | 0.8667 |
| XGBoost  |        | 5.25k   | 0.8656   | 0.8470  | 0.8534    | 0.8656 |
| DeepSeek |        | 10.5k   | 0.9051   | 0.9122  | 0.9325    | 0.9051 |
| DeepSeek |        | 5.25k   | 0.9255   | 0.9250  | 0.9347    | 0.9255 |
Table13: Per-classperformanceoftheDeepSeekmodelduringinference(imbalancedsamples)
|     | Attackclass           |     | F1Score | Precision | Recall |     |
| --- | --------------------- | --- | ------- | --------- | ------ | --- |
|     | Normal                |     | 0.9993  | 1.0000    | 0.9986 |     |
|     | DDoS_UDP              |     | 0.5823  | 0.5058    | 0.6860 |     |
|     | DDoS_ICMP             |     | 0.3015  | 0.5381    | 0.2095 |     |
|     | SQL_injection         |     | 0.9912  | 0.9883    | 0.9941 |     |
|     | Password              |     | 0.9907  | 1.0000    | 0.9815 |     |
|     | Vulnerability_scanner |     | 0.9947  | 0.9936    | 0.9957 |     |
|     | DDoS_TCP              |     | 0.7975  | 0.7594    | 0.8396 |     |
|     | DDoS_HTTP             |     | 0.9882  | 0.9863    | 0.9902 |     |
|     | Uploading             |     | 0.9193  | 0.9608    | 0.8812 |     |
|     | Backdoor              |     | 0.8660  | 0.7749    | 0.9813 |     |
|     | Port_Scanning         |     | 0.3395  | 0.4955    | 0.2582 |     |
|     | XSS                   |     | 0.9225  | 0.9690    | 0.8803 |     |
|     | Ransomware            |     | 0.8218  | 0.8300    | 0.8137 |     |
|     | MiTM                  |     | 0.0000  | 0.0000    | 0.0000 |     |
|     | Fingerprinting        |     | 0.0217  | 0.0112    | 0.3636 |     |
Balancedinference Whenevaluatedonabalancedsubset(Table14),DeepSeekclearlyoutperformedXGBoost
acrossallmetrics. Notably,themodeltrainedonfewersamplesslightlysurpassedtheonetrainedwithmore,indicating
bettergeneralization. Per-classmetrics(Table15)confirmexcellentperformanceonfrequentclasseslikePassword,
SQL_injection, and Vulnerability_scanner, while rare or noisy classes such as MiTM and DDoS_ICMP remain
challenging.
Table14: Inferenceresultswithrandomlysampledbalanceddata(20,415samples)
| Model    |     | Train. samples | Accur. | F1Score | Prec.  | Recall |
| -------- | --- | -------------- | ------ | ------- | ------ | ------ |
| XGBoost  |     | 10.5k          | 0.5383 | 0.5147  | 0.6444 | 0.5383 |
| XGBoost  |     | 5.25k          | 0.5372 | 0.5169  | 0.6362 | 0.5372 |
| DeepSeek |     | 10.5k          | 0.7404 | 0.7239  | 0.7496 | 0.7404 |
| DeepSeek |     | 5.25k          | 0.7487 | 0.7423  | 0.7852 | 0.7487 |
5.4 Detectionwithmitigationactions
ThemitigationgenerationresultsareespeciallypositivefortheDeepSeekandLLaMAmodels,whichachieved100%
qualityinmultipleclassesaccordingtoROUGE-LandCosineSimilaritymetrics.Notably,thesemodelsoftengenerated
correctmitigationsevenwhenthepredictedattacktypewasincorrect,demonstratingstrongsemanticgeneralization.
Incontrast,Qwendidnotreachthesamelevelofperformance. Oneplausibleexplanationisthattheinitialmitigation
samplesusedforfine-tuningweregeneratedusingDeepSeek,whichisbasedontheLLaMAarchitecture,potentially
favoring both during training. As shown in Table 16, Qwen still obtains high scores in both metrics, but does not
consistentlyreproducetheexpectedmitigationswithperfectalignment.
6 Conclusions
Inthispaper,wehaveexploredtheapplicationoflargelanguagemodels(LLMs)toanomalydetectionandmitigation
generationinIoTsecuritylogs. UsingtheEdge-IIoTsetdataset,weconductedacompletemethodologythatincludes
datapreprocessing,featureselection,andtheevaluationofmultiplemodels. Twoclassificationtaskswereaddressed:
binary detection (malicious vs. benign) and multi-class classification (attack type identification). The dataset was
normalizedandstructuredforLLMinput,andseveralmodelvariantsweretrainedandassessed.
12

APREPRINT-SEPTEMBER10,2025
Table15: Per-classperformanceoftheDeepSeekmodelduringinference(balancedsamples)
| Attackclass           | F1Score | Precision Recall |
| --------------------- | ------- | ---------------- |
| Normal                | 0.9982  | 1.0000 0.9964    |
| DDoS_UDP              | 0.4212  | 0.3100 0.6571    |
| DDoS_ICMP             | 0.2355  | 0.3153 0.1879    |
| SQL_injection         | 0.9784  | 0.9692 0.9879    |
| Password              | 0.9856  | 0.9956 0.9757    |
| Vulnerability_scanner | 0.9961  | 1.0000 0.9921    |
| DDoS_TCP              | 0.6604  | 0.5511 0.8236    |
| DDoS_HTTP             | 0.9774  | 0.9652 0.9900    |
| Uploading             | 0.9104  | 0.9531 0.8714    |
| Backdoor              | 0.8668  | 0.7857 0.9664    |
| Port_Scanning         | 0.3603  | 0.6446 0.2500    |
| XSS                   | 0.9349  | 0.9819 0.8921    |
| Ransomware            | 0.8915  | 0.9221 0.8629    |
| MiTM                  | 0.4844  | 1.0000 0.3196    |
| Fingerprinting        | 0.2626  | 0.2644 0.2607    |
Table16: QualityofmitigationsgeneratedbyQwenperattackclass
| Attackclass           | ROUGE-L | CosineSimilarity |
| --------------------- | ------- | ---------------- |
| Backdoor              | 0.9957  | 0.9997           |
| Vulnerability_scanner | 1.0000  | 1.0000           |
| SQL_injection         | 0.9853  | 0.9995           |
| DDoS_UDP              | 1.0000  | 1.0000           |
| Port_Scanning         | 0.9894  | 0.9992           |
| DDoS_HTTP             | 1.0000  | 1.0000           |
| DDoS_TCP              | 1.0000  | 1.0000           |
| MITM                  | 1.0000  | 1.0000           |
| DDoS_ICMP             | 1.0000  | 1.0000           |
| Ransomware            | 1.0000  | 1.0000           |
| Password              | 0.8862  | 0.9582           |
| Fingerprinting        | 1.0000  | 1.0000           |
| XSS                   | 1.0000  | 1.0000           |
| Uploading             | 1.0000  | 1.0000           |
Wecomparedtheperformanceofclassicalmachinelearningmodels(RandomForest,XGBoost,LightGBM,MLP)
with three open-source LLMs (DeepSeek-R1, LLaMA 3.2, Qwen 2.5) under zero-shot, few-shot, and fine-tuning
configurations. While both model families reached perfect scores in binary classification when sufficient training
datawasavailable,LLMssignificantlyoutperformedclassicalmodelsinmulti-classtasks. DeepSeekandLLaMA
consistentlyrankedhighest,withDeepSeekreachingupto0.7479F1-scoreevenwhentrainedonfewersamples.
WealsodesignedamitigationgenerationmoduleusingtheMITRECAPECframework. DeepSeekwasusedtogenerate
IoT-adaptedmitigationactionsbasedongeneralCAPECattackdescriptions. Thesespecificsampleswerethenusedto
fine-tunethethreeLLMs. Themodels,especiallyDeepSeekandLLaMA,achievedperfectornear-perfectperformance
insemanticandlexicalevaluationmetrics(ROUGE-Landcosinesimilarity),confirmingtheirabilitytonotonlydetect
threatsbutalsoproducecontext-awareresponses—anaspectrarelyaddressedinpreviouswork.
DeepSeek was the most robust and consistent model across all tasks, with perfect or near-perfect scores in both
classificationandmitigationgeneration. LLaMAalsoperformedremarkablywelldespiteitssmallersize,makingit
attractivefordeploymentinconstrainedenvironmentssuchasedgeorembeddedsystems.
Overall,ourresultsdemonstratethatfine-tunedLLMsofferahighlyeffectivesolutionforbothdetectionandresponse
inIoTsecuritylogs. Theyoutperformtraditionalapproachesinmulti-classclassificationandintroducetheaddedvalue
ofgeneratingactionablemitigations.
13

APREPRINT-SEPTEMBER10,2025
Acknowledgments
The authors would like to acknowledge the support of R&D project PID2022-136684OB-C21 (Fun4Date) funded
bytheSpanishMinistryofScienceandInnovationMCIN/AEI/10.13039/501100011033andTUCAN6-CM(TEC-
2024/COM-460),fundedbyCM(ORDEN5696/2024)
References
[1] W.Xu,L.Huang,A.Fox,D.Patterson,andM.I.Jordan,“Detectinglarge-scalesystemproblemsbymining
consolelogs,”inProceedingsoftheACMSIGOPS22ndSymposiumonOperatingSystemsPrinciples,2009,pp.
117–132.
[2] F.T.Liu,K.M.Ting,andZ.-H.Zhou,“Isolationforest,”in2008EighthIEEEInternationalConferenceonData
Mining. IEEE,2008,pp.413–422.
[3] Y.Wang,J.Wong,andA.Miner,“Anomalyintrusiondetectionusingoneclasssvm,”inProceedingsfromthe
FifthAnnualIEEESMCInformationAssuranceWorkshop. IEEE,2004,pp.358–364.
[4] X. Han, S. Yuan, and M. Trabelsi, “LogGPT: Log anomaly detection via GPT,” in 2023 IEEE International
ConferenceonBigData(BigData),2023,pp.1117–1122.
[5] T.Cui,S.Ma,Z.Chen,T.Xiao,S.Tao,Y.Liu,S.Zhang,D.Lin,C.Liu,Y.Cai,W.Meng,Y.Sun,andD.Pei,
“LogEval: Acomprehensivebenchmarksuiteforlargelanguagemodelsinloganalysis,”_eprint: 2407.01896.
[Online].Available: https://arxiv.org/abs/2407.01896
[6] S.Akhtar,S.Khan,andS.Parkinson,“LLM-basedeventloganalysistechniques: Asurvey,”_eprint: 2502.00677.
[Online].Available: https://arxiv.org/abs/2502.00677
[7] M.A.Ferrag,M.Ndhlovu,N.Tihanyi,L.C.Cordeiro,M.Debbah,T.Lestable,andN.S.Thandi,“Revolutionizing
cyber threat detection with large language models: A privacy-preserving BERT-based lightweight model for
IoT/IIoTdevices,”IEEEAccess,vol.12,pp.23733–23750,2024.
[8] A.A.etal.,“Ton_iotdatasets,”https://research.unsw.edu.au/projects/toniot-datasets,2020,accessed: 2025-04-16.
[9] N. Koroniotis, N. Moustafa, E. Sitnikova, and B. Turnbull, “Towards the development of realistic botnet
datasetintheinternetofthingsfornetworkforensicanalytics: Bot-iotdataset,”FutureGenerationComputer
Systems, vol.100, pp.779–796, 2019.[Online].Available: https://www.sciencedirect.com/science/article/pii/
S0167739X18327687
[10] G. Tian, N. Luktarhan, H. Wu, and Z. Shi, “CLDTLog: System log anomaly detection method based
on contrastive learning and dual objective tasks,” Sensors, vol. 23, no. 11, 2023. [Online]. Available:
https://www.mdpi.com/1424-8220/23/11/5042
[11] H. Guo, S. Yuan, and X. Wu, “LogBERT: Log anomaly detection via BERT,” in 2021 International Joint
ConferenceonNeuralNetworks(IJCNN),2021,pp.1–8.
[12] M. Du, F. Li, G. Zheng, and V. Srikumar, “Deeplog: Anomaly detection and diagnosis from system logs
throughdeeplearning,”inProceedingsofthe2017ACMSIGSACConferenceonComputerandCommunications
Security (CCS ’17). Association for Computing Machinery, 2017, pp. 1285–1298. [Online]. Available:
https://doi.org/10.1145/3133956.3134015
[13] R.Zhou,P.Sun,S.Tao,R.Zhang,W.Meng,Y.Liu,Y.Zhu,Y.Liu,D.Pei,S.Zhang,andY.Chen,“Loganomaly:
Unsuperviseddetectionofsequentialandquantitativeanomaliesinunstructuredlogs,”inProceedingsofthe28th
InternationalJointConferenceonArtificialIntelligence(IJCAI),2019,pp.4739–4745.
[14] A.OlinerandJ.Stearley,“Whatsupercomputerssay: Astudyoffivesystemlogs,”in37thAnnualIEEE/IFIP
InternationalConferenceonDependableSystemsandNetworks(DSN’07). IEEE,2007,pp.575–584.
[15] F.Hadadi,Q.Xu,D.Bianculli,andL.Briand,“LLMmeetsML:Data-efficientanomalydetectiononunseen
unstablelogs,”_eprint: 2406.07467.[Online].Available: https://arxiv.org/abs/2406.07467
[16] G.Balan,C.-A.Simion,andD.T.Gavrilut,“Fine-tuningllmsvsnon-generativemachinelearningmodels: A
comparativestudyofmalwaredetection,”inProceedingsofthe17thInternationalConferenceonAgentsand
ArtificialIntelligence(ICAART). ScitePress,2025.
[17] S.G.etal.,“Iot-23dataset,”https://www.stratosphereips.org/datasets-iot23,2020,accessed: 2025-04-16.
[18] C.I.forCybersecurity,“Cicdatasets,”https://www.unb.ca/cic/datasets/index.html,2021,accessed: 2025-04-16.
14

APREPRINT-SEPTEMBER10,2025
[19] “Rt-iot2022: Real-timeinternetofthingsdataset,”https://archive.ics.uci.edu/dataset/942/rt-iot2022,accessed:
2025-04-16.
[20] M. A. F. et al., “Edge-iiotset: Cyber security dataset of iot & iiot,” https://www.kaggle.com/datasets/
mohamedamineferrag/edgeiiotset-cyber-security-dataset-of-iot-iiot,accessed: 2025-04-16.
[21] M.Guastalla,Y.Li,A.Hekmati,andB.Krishnamachari,“ApplicationoflargelanguagemodelstoDDoSattack
detection,”inSecurityandPrivacyinCyber-PhysicalSystemsandSmartVehicles,Y.Chen,C.-W.Lin,B.Chen,
andQ.Zhu,Eds. SpringerNatureSwitzerland,2024,pp.83–99.
[22] J.Zhang,H.Wen,L.Deng,M.Xin,Z.Li,L.Li,H.Zhu,andL.Sun,“HackMentor: Fine-tuninglargelanguage
models for cybersecurity,” in 2023 IEEE 22nd International Conference on Trust, Security and Privacy in
ComputingandCommunications(TrustCom),2023,pp.452–461.
[23] E.J.Hu,Y.Shen,P.Wallis,Z.Allen-Zhu,Y.Li,S.Wang,L.Wang,andW.Chen,“Lora: Low-rankadaptationof
largelanguagemodels,”2021.[Online].Available: https://arxiv.org/abs/2106.09685
[24] M.Zhang,X.Liang,F.Tian,Y.Yang,H.Yu,andB.Li,“LLM4itd: Insiderthreatdetectionwithfine-tunedlarge
languagemodels,”in2024InternationalConferenceonInteractiveIntelligentSystemsandTechniques(IIST),
2024,pp.236–241.
[25] G. Batmaz, “Building cyber language models to unlock new cybersecurity capabilities.” [Online]. Available:
https://developer.nvidia.com/blog/building-cyber-language-models-to-unlock-new-cybersecurity-capabilities/
[26] E. Karlsen, X. Luo, N. Zincir-Heywood, and M. Heywood, “Benchmarking large language models for log
analysis,security,andinterpretation,”JournalofNetworkandSystemsManagement,vol.32,no.3,p.59,2024.
[Online].Available: https://doi.org/10.1007/s10922-024-09831-x
[27] I.Labs,“BuildingadynamicparserlessnetworklogandsecurityalertplatformwithLLMandpydantic.”[Online].
Available: https://ithy.com/article/llm-pydantic-log-parser-security-kia8dv2t
[28] A. Z. H. Yang, H. Tian, H. Ye, R. Martins, and C. L. Goues, “Security vulnerability detection with
multitask self-instructed fine-tuning of large language models,” _eprint: 2406.05892. [Online]. Available:
https://arxiv.org/abs/2406.05892
[29] C.Li,Z.Zhu,J.He,andX.Zhang,“RedChronos: Alargelanguagemodel-basedloganalysissystemforinsider
threatdetectioninenterprises,”_eprint: 2503.02702.[Online].Available: https://arxiv.org/abs/2503.02702
[30] M. Boffa, I. Drago, M. Mellia, L. Vassio, D. Giordano, R. Valentim, and Z. B. Houidi, “LogPrécis:
Unleashing language models for automated malicious log analysis: Précis: A concise summary of essential
points, statements, or facts,” Computers & Security, vol. 141, p. 103805, 2024. [Online]. Available:
https://www.sciencedirect.com/science/article/pii/S0167404824001068
[31] T. O’Brien, “Mitre att&ck labeling of cyber threat intelligence via llm,” https://sansorg.egnyte.com/dl/
I7dMyUXrb3,2024,sANSInstitute,diciembre2024.
[32] Y. Zhang, Z. Chen, X. Liu, B. Zhang, L. Wang, and J. Wu, “When llms meet cybersecurity:
A systematic literature review,” Cybersecurity, vol. 8, p. 55, 2025. [Online]. Available: https:
//cybersecurity.springeropen.com/articles/10.1186/s42400-025-00361-w
[33] MITRE,“Capec: Commonattackpatternenumerationandclassification,”Últimoacceso: abrilde2024.[Online].
Available: https://capec.mitre.org/
[34] H. Face, “Transformers: State-of-the-art machine learning for pytorch, tensorflow, and jax,” 2023, https://
huggingface.co.
[35] UnslothTeam,“Unsloth,”2024,https://unsloth.ai/.
[36] DeepSeekAI,“Deepseek,”2024,https://huggingface.co/deepseek-ai.
[37] MetaAI,“Llama,”2024,https://huggingface.co/meta-llama.
[38] AlibabaDAMOAcademy,“Qwen,”2024,https://huggingface.co/Qwen.
15

"""App-independent contracts: mapping variations, renamed schemas and non-policy links."""
import json
import unittest
from unittest.mock import patch

from ap_eye.collector.exact_search import CollectionError, NoIndexMappings, exact_field, mapped_body
from ap_eye.collector.session import es_search, group_session
from ap_eye.collector.session_summary import summarize_session
from ap_eye.model.stage2 import prepare_input, session_facts, session_refs, render_stage2_prompt
from ap_eye.screening.ownership import Ownership
from ap_eye.tests.test_collector_session import FakeES, doc, JOHN


class MappingTests(unittest.TestCase):
    def test_tool_selection_and_judgment_share_runner_context(self):
        from ap_eye.model.backends.ollama import OllamaBackend
        backend=OllamaBackend(model='test-local')
        reply={'message':{'content':'{}','tool_calls':[]},'done':True,'done_reason':'stop'}
        with patch.object(backend,'_open',return_value=reply) as opened:
            backend.select_tool({'type':'function','function':{'name':'read_session','parameters':{}}})
            backend.generate_structured('system','user',{'type':'object'})
            contexts=[json.loads(call.args[0].data)['options']['num_ctx'] for call in opened.call_args_list]
        self.assertEqual(contexts,[16384,16384])

    def test_keyword_text_and_custom_exact_subfields(self):
        for definition, expected in (({'type':'keyword'}, 'f'),
            ({'type':'text','fields':{'keyword':{'type':'keyword'}}},'f.keyword'),
            ({'type':'text','fields':{'exact':{'type':'keyword'}}},'f.exact')):
            self.assertEqual(exact_field({'properties':{'f':definition}},'f',['id']),expected)

    def test_flattened_nested_keys_keep_original_query(self):
        mapping={'properties':{'headers':{'type':'flattened'}}}
        self.assertEqual(exact_field(mapping,'headers.session.identifier',['hmac:abc']),'headers.session.identifier')
        explicit={'properties':{'f':{'type':'text','fields':{'keyword':{'type':'keyword'}}}}}
        self.assertEqual(exact_field(explicit,'f.keyword',['id']),'f.keyword')

    def test_unsafe_mappings_fail_instead_of_empty_session(self):
        for definition in ({'type':'text'}, {'type':'keyword','index':False},
                           {'type':'keyword','normalizer':'lowercase'}, {'type':'keyword','ignore_above':2}):
            with self.assertRaises(CollectionError):
                exact_field({'properties':{'f':definition}},'f',['AbCd'])

    def test_mixed_indices_each_use_own_exact_field(self):
        body={'query':{'term':{'f':'id'}},'size':3}
        mappings={'one':{'mappings':{'properties':{'f':{'type':'keyword'}}}},
                  'two':{'mappings':{'properties':{'f':{'type':'text','fields':{'raw':{'type':'keyword'}}}}}}}
        result=mapped_body(body,mappings)
        branches=result['query']['bool']['should']
        self.assertEqual(branches[0]['bool']['filter'],[{'term':{'_index':'one'}},{'term':{'f':'id'}}])
        self.assertEqual(branches[1]['bool']['filter'],[{'term':{'_index':'two'}},{'term':{'f.raw':'id'}}])
        self.assertEqual(body['query'],{'term':{'f':'id'}})

    def test_unmapped_field_and_no_mappings_are_distinct(self):
        self.assertIsNone(exact_field({},'f',['id']))
        with self.assertRaises(NoIndexMappings):mapped_body({'query':{'term':{'f':'id'}}},{})
        with self.assertRaises(CollectionError) as raised:
            mapped_body({'query':{'term':{'f':'id'}}},{'one':{'mappings':{}}})
        self.assertNotIsInstance(raised.exception, NoIndexMappings)

    def test_transport_maps_search_and_rejects_partial_results(self):
        class Reply:
            def __init__(self,value):self.value=json.dumps(value).encode()
            def read(self):return self.value
            def __enter__(self):return self
            def __exit__(self,*args):pass
        mapping={'records':{'mappings':{'properties':{'f':{'type':'text','fields':{'keyword':{'type':'keyword'}}}}}}}
        with patch.dict('os.environ',{'ES_PASSWORD':'test-only'}), patch('urllib.request.urlopen',side_effect=[Reply(mapping),Reply({'hits':{'hits':[]},'timed_out':True})]) as opened:
            with self.assertRaises(CollectionError):es_search('records')({'query':{'term':{'f':'id'}}})
            actual=json.loads(opened.call_args_list[1].args[0].data)
            self.assertIn('f.keyword',json.dumps(actual))
            self.assertEqual(opened.call_args_list[0].args[0].full_url,'http://127.0.0.1:9200/records/_mapping')

    def test_empty_mapping_before_first_index_is_read_again(self):
        class Reply:
            def __init__(self,value):self.value=json.dumps(value).encode()
            def read(self):return self.value
            def __enter__(self):return self
            def __exit__(self,*args):pass
        mapping={'records':{'mappings':{'properties':{'f':{'type':'keyword'}}}}}
        with patch.dict('os.environ',{'ES_PASSWORD':'test-only'}), patch('urllib.request.urlopen',side_effect=[Reply({}),Reply(mapping),Reply({'hits':{'hits':[]}})]):
            search=es_search('records')
            with self.assertRaises(CollectionError):search({'query':{'term':{'f':'id'}}})
            self.assertEqual(search({'query':{'term':{'f':'id'}}}),[])


class RelationAndConfigTests(unittest.TestCase):
    def scenario(self, root, login_key, identity_key, owner_key):
        docs=[doc(1,root+'/open','login',method='POST',body={login_key:JOHN,identity_key:'PRIVATE-CALLER'}),
              doc(2,root+'/catalog','list',auth=JOHN,body={'opaqueCode':'PRIVATE-OBJECT','email':'PRIVATE-EMAIL'}),
              doc(3,root+'/read','anchor',auth=JOHN,body={owner_key:'PRIVATE-OTHER','shareMode':'shared'}),
              doc(4,root+'/future','future',auth=JOHN,body={owner_key:'FUTURE'})]
        docs[2]['url']['query']='selector=PRIVATE-OBJECT'
        ownership=Ownership({'logins':{'POST '+root+'/open':{'token':'/'+login_key,'user':'/'+identity_key}},
                             'owners':{'GET '+root+'/read':{'owner':'/'+owner_key}}})
        events=group_session(FakeES(docs),'anchor',through_anchor=True)
        return summarize_session(events,ownership=ownership),ownership

    def test_renamed_endpoints_and_arbitrary_owner_fields_preserve_same_relation(self):
        for root,token,user,owner in (('/opaque/v9','ticket','principalCode','writer'),
                                       ('/new/rpc','grant','memberNo','createdBy')):
            summary,_=self.scenario(root,token,user,owner)
            anchor=next(e for e in summary['events'] if e.get('anchor'))
            self.assertEqual(len(summary['events']),3)
            self.assertEqual(anchor['resp']['owner_source'],'config')
            self.assertEqual(anchor['resp']['owner_status'],'ok')
            actor=summary['actors'][anchor['actor']]
            self.assertNotEqual(actor['ids']['/'+user],anchor['resp']['owners'][0])
            links=summary['relations']['items']
            self.assertEqual((links[0]['from']['seq'],links[0]['to']['seq']),(2,3))
            self.assertEqual(links[0]['to']['pointer'],'/selector')
            for secret in ('PRIVATE-CALLER','PRIVATE-OBJECT','PRIVATE-EMAIL','PRIVATE-OTHER','hmac:', 'FUTURE'):
                self.assertNotIn(secret,json.dumps(summary))
            self.assertLessEqual(len(json.dumps(summary).encode()),32768)
            refs=session_refs(summary)
            self.assertEqual(refs['ev:session:relations'],'observation')
            self.assertNotIn('authorization',refs.values())
            system,_=render_stage2_prompt(prepare_input({'status':'ok','decision':'suspect'},session=summary))
            self.assertIn('observation',system)

    def test_shared_visibility_does_not_become_foreign_read_violation(self):
        summary,config=self.scenario('/opaque','ticket','principalCode','writer')
        events=group_session(FakeES([doc(1,'/opaque/read','anchor',auth=JOHN,
                    body={'writer':'PRIVATE-OTHER','shareMode':'shared'})]),'anchor')
        config=Ownership({'owners':{'GET /opaque/read':{'owner':'/writer','visibility':'/shareMode','public':['shared']}}})
        shared=summarize_session(events,ownership=config)
        anchor=shared['events'][0]
        self.assertEqual(anchor['resp']['owners'],[])
        self.assertEqual(anchor['resp']['owner_status'],'public')
        self.assertNotIn('authorization',session_refs(shared).values())

    def test_unconfigured_fields_are_not_adopted_as_owners(self):
        events=group_session(FakeES([doc(1,'/anything','anchor',auth=JOHN,body={'writer':'someone'})]),'anchor')
        summary=summarize_session(events)
        self.assertNotIn('owners',summary['events'][0].get('resp',{}))
        self.assertEqual(summary['actors'],{})

    def test_unconfigured_name_candidates_stay_non_authoritative(self):
        events=group_session(FakeES([doc(1,'/anything','anchor',auth=JOHN,
                                         body={'creatorId':'someone','note':'x'})]),'anchor')
        summary=summarize_session(events)
        resp=summary['events'][0]['resp']
        self.assertEqual(resp['owner_source'],'name')
        self.assertEqual(resp['owner_candidates'],[resp['fields']['creatorId']])
        self.assertNotIn('owners',resp)
        self.assertNotIn('owner_status',resp)
        self.assertNotIn('owner_is_other',resp)
        self.assertNotIn('authorization',session_refs(summary).values())
        self.assertEqual(session_facts(summary),{'access':'returned'})
        self.assertNotIn('someone',json.dumps(summary))

    def test_relation_references_survive_budget_only_when_source_events_survive(self):
        summary,_=self.scenario('/opaque','ticket','principalCode','writer')
        events=group_session(FakeES([doc(n,'/long/path/'+str(n),str(n),auth=JOHN,body={'x':'SAME-VALUE'})
                                    for n in range(1,35)]),'34',through_anchor=True)
        for e in events:e['query']='anything=SAME-VALUE'
        small=summarize_session(events,max_bytes=2048)
        ids={e['seq'] for e in small['events']}
        for link in small.get('relations',{}).get('items',[]):
            self.assertIn(link['from']['seq'],ids);self.assertIn(link['to']['seq'],ids)
        self.assertLessEqual(len(json.dumps(small,ensure_ascii=False).encode()),2048)

    def test_failed_login_cannot_confirm_identity(self):
        docs=[doc(1,'/opaque/open','login',method='POST',body={'ticket':JOHN,'principalCode':'USER'}),
              doc(2,'/opaque/read','anchor',auth=JOHN)]
        docs[0]['http']['response']['status_code']=401
        config=Ownership({'logins':{'POST /opaque/open':{'token':'/ticket','user':'/principalCode'}}})
        self.assertEqual(summarize_session(group_session(FakeES(docs),'anchor'),ownership=config)['actors'],{})

    def test_cookie_login_with_renamed_identity_field(self):
        docs=[doc(1,'/opaque/open','login',method='POST',set_cookie={'sessionid':'hmac:cookie'},body={'person':{'key':'PRIVATE-USER'}}),
              doc(2,'/opaque/read','anchor',cookie={'sessionid':'hmac:cookie'},body={'writer':'PRIVATE-OTHER'})]
        config=Ownership({'logins':{'POST /opaque/open':{'cookie':'sessionid','user':'/person/key'}},
                          'owners':{'GET /opaque/read':{'owner':'/writer'}}})
        summary=summarize_session(group_session(FakeES(docs),'anchor',through_anchor=True),ownership=config)
        event=next(e for e in summary['events'] if e.get('anchor'))
        self.assertEqual(summary['actors'][event['actor']]['source'],'config')
        self.assertNotIn('hmac:',json.dumps(summary))
        self.assertNotIn('PRIVATE-',json.dumps(summary))



class ThroughAnchorBudgetTests(unittest.TestCase):
    def test_later_logs_do_not_push_out_earlier_self_lookup(self):
        # #282 review: requests after the anchor filled the reverse search budget, then the final cut left the anchor alone
        docs=[doc(1,'/api/profile','self',auth=JOHN,body={'user':'me'}),doc(2,'/api/getNote','anchor',auth=JOHN)]
        docs+=[doc(2,'/api/later','later-%d'%n,auth=JOHN) for n in range(6)]+[doc(3,'/api/later','next',auth=JOHN)]
        for n,item in enumerate(docs):
            item['log']={'offset':n}
        events=group_session(FakeES(docs),'anchor',limit=3,through_anchor=True)
        self.assertEqual([e['request_id'] for e in events],['self','anchor'])


if __name__=='__main__':unittest.main()

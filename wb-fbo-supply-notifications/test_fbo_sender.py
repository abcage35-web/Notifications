import io, os, socket, subprocess
from contextlib import redirect_stdout
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch
import send_pachca_report as s
import wb_report_delivery as w

class SenderTests(TestCase):
    def check(self, mode):
        with TemporaryDirectory() as td:
            d=Path(td)
            report={k:str(d/n) for k,n in [('md','pachca_fbo_supplies_sheet_2026-12-17.md'),('message','body.txt'),('thread_message','thread.txt')]}
            Path(report['md']).write_bytes(b'FBO fixture')
            Path(report['message']).write_text('Identical body')
            Path(report['thread_message']).write_text('Thread fixture' if mode=='thread' else '')
            _, name, basename=s.edition_attachment(report['md'])
            key='attaches/test/'+basename
            old_mode=mode in ('fresh','thread','wrong')
            candidate=dict(id=12,user_id=w.BOT_USER_ID,chat_id=int(w.TEST_CHAT_ID),content='Identical body',
                created_at='2026-12-12T05:01:00Z' if old_mode else '2026-12-17T05:01:00Z',
                files=[] if mode=='missing' else [dict(id=9,name=name,key=key,file_type='file')])
            if old_mode:
                candidate['files'][0] = dict(candidate['files'][0],name=name.replace('17.md','12.md'),key='attaches/test/old-edition.md')
            calls=[]
            def response(data):
                return SimpleNamespace(raise_for_status=lambda:None,json=lambda:data)
            def get(url, **kwargs):
                route=url.removeprefix(w.PACHCA_API_BASE)
                if route=='/profile': return response({'data':dict(id=w.BOT_USER_ID,bot=True)})
                if route=='/chats/'+w.TEST_CHAT_ID: return response({'data':dict(id=int(w.TEST_CHAT_ID),name=w.TEST_CHAT_NAME,archived=False,personal=False,public=False)})
                if route=='/messages': return response({'data':[candidate],'meta':{'paginate':{'has_next':False}}})
                if route=='/messages/12': return response({'data':candidate})
                if route=='/messages/13':
                    return response({'data':dict(candidate,id=13,files=[dict(id=10,name=name,file_type='file',key='wrong.md' if mode=='wrong' else key)])})
                if route=='/messages/15': return response({'data':dict(candidate,id=15,chat_id=14,root_chat_id=int(w.TEST_CHAT_ID))})
                raise AssertionError(route)
            def post(url, **kwargs):
                calls.append(url)
                if url==w.PACHCA_API_BASE+'/uploads':
                    return response({'key':'attaches/test/${filename}','direct_url':'https://fixture.invalid/upload'})
                if url=='https://fixture.invalid/upload':
                    multipart=dict(kwargs['files'])
                    self.assertEqual(multipart['key'][1],key)
                    self.assertEqual(multipart['file'][0],name)
                    self.assertEqual(multipart['file'][1].read(),b'FBO fixture')
                    return response({})
                if url==w.PACHCA_API_BASE+'/messages':
                    payload=kwargs['json']['message']
                    if payload['entity_type']=='thread':
                        self.assertEqual(payload['entity_id'],14)
                        return response({'data':{'id':15}})
                    self.assertEqual(payload['entity_id'],int(w.TEST_CHAT_ID))
                    self.assertEqual(payload['files'][0]['key'],key)
                    self.assertEqual(payload['files'][0]['name'],name)
                    return response({'data':{'id':13}})
                if url==w.PACHCA_API_BASE+'/messages/13/thread': return response({'data':{'id':14}})
                raise AssertionError(url)
            with patch.dict(os.environ,{'PACHCA_TOKEN':'fixture','PACHCA_CHAT_ID':w.TEST_CHAT_ID,'REPORT_TZ':'Asia/Tbilisi'}), patch.object(socket.socket,'connect',side_effect=AssertionError('network disabled')), patch.object(subprocess,'run',side_effect=AssertionError('real builder disabled')), patch.object(s,'build_report',return_value=report), patch.object(s.requests,'get',side_effect=get), patch.object(s.requests,'post',side_effect=post), redirect_stdout(io.StringIO()) as out:
                if mode in ('missing','wrong'):
                    with self.assertRaisesRegex(RuntimeError,'without send' if mode=='missing' else 'do not replay'):
                        s.main()
                else:
                    s.main()
                    self.assertIn('already_delivered' if mode=='same' else '"message_id": 13',out.getvalue())
            self.assertEqual(len(calls), {'fresh':3,'wrong':3,'same':0,'missing':0,'thread':5}[mode])

    def test_fresh(self): self.check('fresh')
    def test_verified_replay(self): self.check('same')
    def test_missing_same_day(self): self.check('missing')
    def test_wrong_key_after_send(self): self.check('wrong')
    def test_thread(self): self.check('thread')
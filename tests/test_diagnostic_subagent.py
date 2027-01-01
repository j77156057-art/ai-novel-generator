"""Behavioral acceptance of the trusted diagnostic boundary."""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'backend'))
import unittest

class DiagnosticTests(unittest.TestCase):
    def test_trusted_manifest_and_missing_capability(self):
        from app.agents.diagnostic_skills import load_skill
        skill = load_skill('foundation_input_health', 1, allow_experimental=True)
        self.assertEqual(skill['status'], 'experimental')
        with self.assertRaisesRegex(ValueError, 'missing_capability'):
            load_skill('foundation_input_health', 1, allow_experimental=True, capabilities={})
        with self.assertRaises(ValueError):
            load_skill('../attachment', 1, allow_experimental=True)
        with self.assertRaisesRegex(ValueError, 'experimental'):
            load_skill('foundation_input_health', 1)

    def test_registry_discovery_and_invalid_manifest(self):
        import copy
        from app.agents.registry import get_tool_registry, ALLOWED_READ_ONLY_TOOLS
        from app.agents.diagnostic_skills import load_skill, validate_manifest, discover_skills
        self.assertIn('run_diagnostic_task',ALLOWED_READ_ONLY_TOOLS)
        self.assertTrue(get_tool_registry().resolve('run_diagnostic_task').read_only)
        self.assertEqual(discover_skills(),[])
        manifest=load_skill('foundation_input_health',1,allow_experimental=True)
        for change in [{'status':'validated','source_evidence':[]}, {'steps':[{'capability':'shell'}]}, {'allowed_actions':['exec']}, {'version':True}]:
            bad=copy.deepcopy(manifest);bad.update(change)
            with self.assertRaises(ValueError):validate_manifest(bad)

class ReadBoundaryTests(unittest.TestCase):
    def setUp(self):
        from sqlalchemy import create_engine
        from sqlalchemy.orm import Session
        from app.db import Base
        from app.models import Project, RawNovel, NovelChunk, StyleVoiceCard
        self.engine = create_engine('sqlite://')
        Base.metadata.create_all(self.engine)
        self.db = Session(self.engine)
        self.db.add_all([RawNovel(id=1, title='fixture'), RawNovel(id=2, title='other'),
                        NovelChunk(id=1, novel_id=1, chapter_no=1, idx=0, text='小林说道：“我来核对账簿。”'),
                        NovelChunk(id=2, novel_id=1, chapter_no=2, idx=1,
                                   text='老周说：“本周进度100%_已复核。”'),
                        StyleVoiceCard(novel_id=1, card_id='vc-xiaolin', name='小林', status='active',
                                       scope={'characters': ['小林'], 'aliases': ['林账房']},
                                       lines=[{'text': '我来核对账簿。', 'nouns': []},
                                              {'text': '我从不赊账。', 'nouns': []}]),
                        StyleVoiceCard(novel_id=1, card_id='vc-laozhou', name='老周', status='active',
                                       lines=[{'text': '账目明日再看。', 'nouns': []}]),
                        StyleVoiceCard(novel_id=1, card_id='vc-zhou', name='周会计', status='active',
                                       lines=[{'text': '进度100%_已复核', 'nouns': []}]),
                        Project(id=1, title='scope', reference_novel_ids=[1]),
                        Project(id=2, title='no-voice', reference_novel_ids=[2]),
                        Project(id=3, title='multi', reference_novel_ids=[1, 2]),
                        Project(id=4, title='no-books', reference_novel_ids=[])])
        self.db.commit()

    def tearDown(self):
        self.db.close()
        self.engine.dispose()

    def test_scope_quote_and_business_read_only(self):
        from app.agents.diagnostic import read_capability, VOICE_CLAIM_SOURCE
        from sqlalchemy import event
        from app.models import NovelChunk
        writes=[]
        def guard(conn, cursor, statement, parameters, context, executemany):
            if statement.lstrip().split()[0].upper() in {'UPDATE','DELETE','INSERT','CREATE','ALTER'}:
                writes.append(statement)
                raise AssertionError('business write')
        event.listen(self.engine, 'before_cursor_execute', guard)
        result=read_capability(self.db, 1, 'read_distill_evidence', {'novel_ids':[1], 'character':'小林'})
        # R90：旧项目级 L2 角色账本已删除；证据改读书级声纹卡台词（逐字、可回查）。
        claims=result['data']['claims']
        self.assertEqual(len(claims), 2)
        first=claims[0]
        self.assertEqual(first['claim_ref'], 'v:1:小林:0')
        self.assertEqual(first['name'], '小林')
        self.assertEqual(first['novel_id'], 1)
        self.assertEqual(first['field'], '参考书角色台词样本')
        self.assertEqual(first['quote'], '我来核对账簿。')
        self.assertIn(first['quote'], first['value'])
        self.assertEqual(first['verification'], {'source': 'style_voice_cards.lines', 'verbatim': True})
        self.assertEqual(first['kind'], 'voice_line')
        self.assertEqual(first['status'], 'verbatim_sample')
        self.assertEqual(first['semantic_status'], 'unknown')
        self.assertFalse(first['oversized'])
        self.assertEqual(len(first['quote_locations']), 1)
        location=first['quote_locations'][0]
        self.assertEqual(location['chunk_id'], 1)
        self.assertEqual(location['chapter'], 1)
        self.assertEqual(first['chapter'], 1)
        chunk_text=self.db.get(NovelChunk, 1).text
        self.assertEqual(chunk_text[location['start']:location['end']], first['quote'])
        # 第二条台词不在 chunk 里：给空坐标，不编造位置。
        self.assertEqual(claims[1]['claim_ref'], 'v:1:小林:1')
        self.assertEqual(claims[1]['quote_locations'], [])
        self.assertIsNone(claims[1]['chapter'])
        coverage=result['coverage']
        self.assertEqual(coverage['source'], VOICE_CLAIM_SOURCE)
        self.assertEqual(coverage['total'], 2)
        self.assertEqual(coverage['returned'], 2)
        self.assertIsNone(coverage['next_cursor'])
        self.assertTrue(coverage['complete'])
        self.assertEqual(coverage['character'], '小林')
        with self.assertRaises(PermissionError):
            read_capability(self.db,1,'read_distill_evidence',{'novel_ids':[2]})
        with self.assertRaisesRegex(ValueError,'invalid_aliases'):
            read_capability(self.db,1,'read_distill_evidence',{'aliases':[1]})
        for cap in ['inspect_timeline_state','inspect_narrative_binding']:
            self.assertIn('input_fingerprint', read_capability(self.db,1,cap,{}))
        self.assertEqual(writes,[])

    def test_voice_lines_filter_aliases_and_paging(self):
        from app.agents.diagnostic import read_capability
        # 卡内别名也能把角色名对到声纹卡。
        alias=read_capability(self.db, 1, 'read_distill_evidence', {'novel_ids':[1], 'aliases':['林账房']})
        self.assertEqual([c['name'] for c in alias['data']['claims']], ['小林', '小林'])
        self.assertTrue(alias['coverage']['complete'])
        # 未匹配到卡的角色：没有证据，也不假装覆盖完成。
        missing=read_capability(self.db, 1, 'read_distill_evidence', {'novel_ids':[1], 'character':'查无此人'})
        self.assertEqual(missing['data']['claims'], [])
        self.assertFalse(missing['coverage']['complete'])
        self.assertIn('no_voice_lines_for_character', missing['coverage']['reason'])
        # claim 级分页：total 覆盖全部台词，next_cursor 只在还有下一页时给出。
        page=read_capability(self.db, 1, 'read_distill_evidence', {'novel_ids':[1], 'character':'小林', 'limit':1})
        self.assertEqual(len(page['data']['claims']), 1)
        self.assertEqual(page['coverage']['next_cursor'], 1)
        self.assertFalse(page['coverage']['complete'])
        tail=read_capability(self.db, 1, 'read_distill_evidence',
                             {'novel_ids':[1], 'character':'小林', 'cursor':1, 'limit':1})
        self.assertEqual(len(tail['data']['claims']), 1)
        self.assertIsNone(tail['coverage']['next_cursor'])
        self.assertFalse(tail['coverage']['complete'])
        # 部分参考书没有声纹台词：覆盖缺口要明说，不并进「完成」。
        partial=read_capability(self.db, 3, 'read_distill_evidence', {})
        self.assertEqual(partial['coverage']['missing_novels'], [2])
        self.assertFalse(partial['coverage']['complete'])
        self.assertIn('voices_missing_for_novels', partial['coverage']['reason'])

    def test_voice_claims_without_cards_are_incomplete_not_error(self):
        from app.agents.diagnostic import read_capability
        empty=read_capability(self.db, 2, 'read_distill_evidence', {})
        self.assertEqual(empty['data']['claims'], [])
        self.assertEqual(empty['coverage']['total'], 0)
        self.assertFalse(empty['coverage']['complete'])
        self.assertIn('no_voice_lines', empty['coverage']['reason'])
        no_books=read_capability(self.db, 4, 'read_distill_evidence', {})
        self.assertEqual(no_books['data']['claims'], [])
        self.assertFalse(no_books['coverage']['complete'])
        self.assertIn('no_reference_books', no_books['coverage']['reason'])

    def test_voice_quote_with_sql_wildcards_is_matched_literally(self):
        from app.agents.diagnostic import read_capability
        result=read_capability(self.db, 1, 'read_distill_evidence', {'novel_ids':[1], 'character':'周会计'})
        claim=result['data']['claims'][0]
        self.assertEqual(claim['quote'], '进度100%_已复核')
        self.assertEqual(len(claim['quote_locations']), 1)
        location=claim['quote_locations'][0]
        self.assertEqual(location['chunk_id'], 2)
        self.assertEqual(location['chapter'], 2)
        self.assertEqual(claim['chapter'], 2)

    def test_diagnostic_claim_review_exposes_voice_line_claims(self):
        from app.agents.diagnostic import run_diagnostic_task, VOICE_CLAIM_SOURCE
        class P:
            model='unit'
            def chat(self,*args): return '{"assessment":"unknown","reason":"verbatim sample only"}'
        report=run_diagnostic_task(self.db, 1, task_type='claim_review', novel_ids=[1], character='小林',
                                   allow_experimental=True, provider=P())
        observation=report['observations'][0]
        self.assertEqual(observation['capability'], 'read_distill_evidence')
        claims=observation['data']['claims']
        self.assertEqual([c['quote'] for c in claims], ['我来核对账簿。', '我从不赊账。'])
        self.assertEqual(claims[0]['quote_locations'][0]['chunk_id'], 1)
        self.assertTrue(observation['coverage']['complete'])
        self.assertEqual(observation['coverage']['source'], VOICE_CLAIM_SOURCE)
        self.assertEqual(report['status'], 'completed')

    def test_run_logs_exact_evidence_scope_and_failed_manifest(self):
        import json
        from unittest.mock import patch
        from sqlalchemy import select,event
        from app.models import AgentRun,Evidence
        from app.agents.diagnostic import run_diagnostic_task
        writes=[]
        def guard(conn,cursor,statement,parameters,context,executemany):
            if statement.lstrip().split()[0].upper() in {'INSERT','UPDATE','DELETE'}:
                self.assertTrue('agent_runs' in statement.lower() or 'evidence' in statement.lower())
                writes.append(statement)
        event.listen(self.engine,'before_cursor_execute',guard)
        class P:
            model='unit'
            def chat(self,*args):return '{"assessment":"unknown","reason":"needs review"}'
        result=run_diagnostic_task(self.db,1,task_type='claim_review',character='小林',allow_experimental=True,provider=P())
        run=self.db.get(AgentRun,result['run_id'])
        self.assertEqual(json.loads(run.note),result)
        rows=self.db.scalars(select(Evidence).where(Evidence.run_id==run.id)).all()
        self.assertEqual(len(rows),len(result['observations']))
        for row,obs in zip(rows,result['observations']):
            stored=json.loads(row.snippet)
            self.assertEqual(stored['evidence_ref'],obs['evidence_ref'])
            self.assertEqual(stored['input_fingerprint'],obs['input_fingerprint'])
            self.assertEqual(float(row.score),1.0)
        with self.assertRaises(PermissionError):
            run_diagnostic_task(self.db,1,novel_ids=[2],allow_experimental=True,provider=P())
        with patch('app.agents.diagnostic.load_skill',side_effect=ValueError('missing_capability:future_outline')):
            failed=run_diagnostic_task(self.db,1,allow_experimental=True,provider=P())
        self.assertEqual(failed['status'],'failed')
        self.assertEqual(failed['missing_capabilities'],['future_outline'])
        self.assertFalse(failed['model_participated'])
        self.assertTrue(writes)

    def test_versioned_skill_extension_and_reverification(self):
        import copy
        from unittest.mock import patch
        from app.agents.diagnostic_skills import load_skill
        from app.agents.diagnostic import run_diagnostic_task
        manifest=copy.deepcopy(load_skill('foundation_input_health',1,allow_experimental=True))
        manifest.update(id='timeline_only',version=2,applicable_tasks=['timeline_review'])
        class P:
            model='unit'
            def chat(self,*args): return '{"assessment":"observed","reason":"local observation only"}'
        with patch('app.agents.diagnostic.load_skill',return_value=manifest) as loader:
            first=run_diagnostic_task(self.db,1,task_type='timeline_review',skill_id='timeline_only',skill_version=2,
                                      allow_experimental=True,provider=P())
            loader.assert_called_once_with('timeline_only',2,allow_experimental=True)
            self.assertEqual(first['skill']['version'],2)
            failed=run_diagnostic_task(self.db,1,task_type='claim_review',skill_id='timeline_only',skill_version=2,
                                       allow_experimental=True,provider=P())
            self.assertIn('task_not_applicable',failed['unresolved'])
            self.assertFalse(failed['model_participated'])
        first=run_diagnostic_task(self.db,1,task_type='timeline_review',allow_experimental=True,provider=P())
        again=run_diagnostic_task(self.db,1,task_type='repair_verification',previous_run_id=first['run_id'],
                                  allow_experimental=True,provider=P())
        self.assertFalse(again['input_changed'])
        self.assertIn('independent_semantic_acceptance_required',again['unresolved'])
        with self.assertRaisesRegex(ValueError,'clean_session'):
            self.db.get(__import__('app.models',fromlist=['Project']).Project,1).title='pending'
            run_diagnostic_task(self.db,1,allow_experimental=True,provider=P())

    def test_independent_role_failure_unknown_and_no_promotion(self):
        from app.agents.diagnostic import run_diagnostic_task
        class Provider:
            model='test-diagnostic'
            def chat(self, system, user):
                self.input=(system,user)
                return '{"assessment":"unknown","reason":"Only a local extract, no semantic proof"}'
        p=Provider()
        result=run_diagnostic_task(self.db,1,task_type='claim_review', character='小林',
                                   allow_experimental=True, provider=p)
        self.assertTrue(result['model_participated'])
        self.assertEqual(result['agent_role'],'diagnostic')
        self.assertEqual(result['provider_role'],'assistant')
        self.assertEqual(result['skill']['status'],'experimental')
        self.assertEqual(result['assessment'],'unknown')
        self.assertIn('quote_locations',p.input[1])
        self.assertNotIn('plot_timeline',p.input[1])
        class Broken:
            model='broken'
            def chat(self,*args): raise RuntimeError('secret must not leak')
        failed=run_diagnostic_task(self.db,1,task_type='timeline_review',allow_experimental=True,provider=Broken())
        self.assertEqual(failed['assessment'],'unknown')
        self.assertFalse(failed['model_participated'])
        self.assertNotIn('secret',str(failed))

if __name__ == '__main__': unittest.main()

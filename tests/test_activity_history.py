import json
import multiprocessing
from pathlib import Path
import tempfile
import unittest

from codex_api_proxy.desktop.events import EventLog


def write_history(directory, provider):
    log=EventLog(Path(directory)/(provider+'.jsonl'))
    for index in range(60):
        log.write('connection',provider=provider,message=f'{provider}-{index}')


class ActivityHistoryTests(unittest.TestCase):
    def test_history_is_bounded_on_disk_and_shared_by_providers(self):
        with tempfile.TemporaryDirectory() as directory:
            log=EventLog(Path(directory)/'desktop.jsonl')
            for index in range(245):
                log.write('connection',provider='codex',message=f'event-{index}')
            self.assertEqual(len(log.path.read_text().splitlines()),200)
            self.assertEqual(log.entries()[0]['message'],'event-45')
            self.assertEqual(log.entries()[-1]['message'],'event-244')
            other=EventLog(Path(directory)/'claude.jsonl')
            other.write('started',provider='claude')
            self.assertEqual(len(log.entries()),200)
            self.assertEqual(len(log.entries('claude')),1)
            self.assertEqual(log.path.stat().st_mode & 0o777,0o600)

    def test_old_files_migrate_latest_200_without_losing_provider_order(self):
        with tempfile.TemporaryDirectory() as directory:
            for name,start in [('desktop',0),('codex',180)]:
                entries=[{'time':f'2026-12-16T00:{index//60:02}:{index%60:02}Z','event':'connection','provider':'codex','message':str(index)} for index in range(start,start+180)]
                (Path(directory)/(name+'.jsonl')).write_text(''.join(json.dumps(row)+'\n' for row in entries))
            log=EventLog(Path(directory)/'desktop.jsonl')
            self.assertEqual(len(log.entries()),200)
            self.assertEqual(log.entries()[0]['message'],'160')
            self.assertEqual(log.entries()[-1]['message'],'359')

    def test_concurrent_processes_do_not_drop_or_corrupt_records(self):
        with tempfile.TemporaryDirectory() as directory:
            context=multiprocessing.get_context('spawn')
            jobs=[context.Process(target=write_history,args=(directory,provider)) for provider in ['codex','claude']]
            for job in jobs:job.start()
            for job in jobs:
                job.join(timeout=10)
                self.assertEqual(job.exitcode,0)
            log=EventLog(Path(directory)/'desktop.jsonl')
            rows=log.entries()
            self.assertEqual(len(rows),120)
            self.assertEqual(len({row['message'] for row in rows}),120)

"""Exercise .cloud review saves against the protected SQLite editor."""
from contextlib import contextmanager
import os
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'ui'))

import cloud_editor_store
from cloud_annotation_state import AnnotationSession
from cloud_editor_contract import digest, encoded
from cloud_editor_store import CommitUncertain, EditorStore


def image_record(index):
    return dict(id=f'image-{index}', file=f'images/{index}.png', width=64, height=64,
                group_id='fixture', split='train', reviewed=False, annotations=[])


def masked_annotation():
    return dict(id='target', class_id=0, box=[2, 3, 6, 7], mask=dict(
        encoding='cloud-rle-v1', size=[64, 64], origin=[2, 3], shape=[4, 4], counts=[0, 16]))


@contextmanager
def project(records):
    with tempfile.TemporaryDirectory() as directory, EditorStore.create(Path(directory), 'Fixture') as store:
        with store.connection() as db, db:
            db.executemany('INSERT INTO images VALUES(?,?,?)', (
                (record['id'], index, encoded(record).decode('utf-8'))
                for index, record in enumerate(records)
            ))
        yield store


class CloudEditorSaveTests(unittest.TestCase):
    def test_draft_and_review_reuse_validated_project_and_keep_other_rows(self):
        records = [image_record(index) for index in range(50)]
        with project(records) as store:
            session = AnnotationSession(store)
            session.draft['annotations'] = [masked_annotation()]
            with patch.object(cloud_editor_store, 'manifest_usage', wraps=cloud_editor_store.manifest_usage) as validation:
                session.save_draft()
                self.assertEqual((session.revision, session.cursor, session.original['reviewed']), (1, 0, False))
                self.assertTrue(session.approve())
                self.assertEqual((session.revision, session.cursor), (2, 1))
                validation.assert_not_called()
            with EditorStore(store.root) as reopened:
                saved, revision = reopened.load()
            self.assertEqual(revision, 2)
            self.assertEqual(saved['images'][0], dict(records[0], reviewed=True, annotations=[masked_annotation()]))
            self.assertEqual(saved['images'][1:], records[1:])

    def test_cached_saves_recheck_changed_rows_and_group_assignments(self):
        records = [image_record(0), image_record(1)]
        with project(records) as store:
            store.load()
            with self.assertRaisesRegex(ValueError, 'cross dataset splits'):
                store.commit(dict(records[0], split='test'), revision=0,
                             previous_digest=digest(records[0]), operation='a' * 32)
            with store.connection() as db, db:
                external = dict(records[1], split='test')
                db.execute('UPDATE images SET record=? WHERE id=?',
                           (encoded(external).decode('utf-8'), records[1]['id']))
            with self.assertRaisesRegex(ValueError, 'cross dataset splits'):
                store.commit(dict(records[0], reviewed=True), revision=0,
                             previous_digest=digest(records[0]), operation='b' * 32)
            with store.connection() as db:
                self.assertEqual(db.execute('SELECT revision FROM state').fetchone(), (0,))
                self.assertEqual(db.execute('SELECT record FROM images WHERE id=?', (records[0]['id'],)).fetchone(),
                                 (encoded(records[0]).decode('utf-8'),))

    def test_incremental_save_preserves_project_annotation_budgets(self):
        records = [dict(image_record(0), reviewed=True, annotations=[masked_annotation()]), image_record(1)]
        with project(records) as store:
            store.load()
            record = dict(records[1], reviewed=True, annotations=[masked_annotation()])
            for limit, allowed in [('MAX_ANNOTATIONS', 1), ('MAX_MASK_WORK', 16)]:
                with self.subTest(limit=limit), patch(f'cloud_editor_contract.{limit}', allowed):
                    with self.assertRaisesRegex(ValueError, 'budget exceeded'):
                        store.commit(record, revision=0, previous_digest=digest(records[1]), operation='a' * 32)
            self.assertEqual(store.load()[1], 0)
            self.assertEqual(store.commit(record, revision=0, previous_digest=digest(records[1]), operation='b' * 32), 1)
            with self.assertRaisesRegex(ValueError, 'changed in another editor'):
                store.commit(record, revision=0, previous_digest=digest(records[1]), operation='c' * 32)

    def test_save_reconciles_a_lost_acknowledgment_before_advancing(self):
        with project([dict(image_record(0), annotations=[masked_annotation()]), image_record(1)]) as store:
            session = AnnotationSession(store)
            connect = store.connection

            @contextmanager
            def lost_acknowledgment():
                with connect() as db:
                    yield db
                raise CommitUncertain('Simulated loss of a successful commit acknowledgment')

            with patch.object(store, 'connection', lost_acknowledgment):
                with self.assertRaises(CommitUncertain):
                    session.approve()
            self.assertEqual((session.revision, session.cursor), (0, 0))
            self.assertTrue(session.reconcile())
            self.assertEqual((session.revision, session.cursor), (1, 1))
            self.assertTrue(session.manifest['images'][0]['reviewed'])

    def test_review_updates_image_queue_without_rebuilding_it(self):
        from PySide6.QtCore import QObject
        from PySide6.QtWidgets import QApplication, QComboBox
        from cloud_workspace_ui import CloudWorkspace

        with patch.dict(os.environ, {'QT_QPA_PLATFORM': 'offscreen'}):
            app = QApplication.instance() or QApplication([])
            center = QObject()
            workspace = CloudWorkspace(SimpleNamespace(center=center))
            workspace.timer.stop()
            choice = workspace.image_choice = QComboBox()
            records = [image_record(index) for index in range(200)]
            session = SimpleNamespace(cursor=0, manifest={'images': records})
            workspace._refresh_image_choice(session)
            self.assertEqual(choice.count(), 200)

            removed = []
            choice.model().rowsRemoved.connect(lambda *_: removed.append(True))
            records[0] = dict(records[0], reviewed=True)
            session.cursor = 1
            workspace._refresh_image_choice(session)
            self.assertEqual(removed, [])
            self.assertEqual(choice.itemText(0), '1. ✓ 0.png')
            self.assertEqual(choice.currentText(), '2. ○ 1.png')
            self.assertEqual(choice.currentData(), 1)

            session.manifest['images'] = [image_record(index) for index in range(200, 400)]
            workspace._refresh_image_choice(session)
            self.assertTrue(removed)
            self.assertEqual(choice.currentText(), '2. ○ 201.png')
            workspace._refresh_image_choice(None)
            self.assertEqual(choice.count(), 0)
            app.processEvents()

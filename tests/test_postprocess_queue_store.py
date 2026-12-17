import asyncio
import os
import sys
import tempfile
import unittest

_SRC_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), '..', 'src'))
if _SRC_DIR not in sys.path:
    sys.path.insert(0, _SRC_DIR)


def _preload_blrec_net() -> None:
    if 'blrec.bili.net' in sys.modules:
        return

    async def _load() -> None:
        import blrec.bili.net as _net

        await _net.connector.close()

    asyncio.run(_load())


_preload_blrec_net()
import blrec.setting  # noqa: F401, E402

from blrec.postprocess.queue_store import (
    PostprocessQueueStore,
    PostprocessTaskStatus,
)


def _write_nonempty(path: str, data: bytes = b'content') -> str:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, 'wb') as f:
        f.write(data)
    return path


class TestPostprocessQueueStore(unittest.TestCase):
    def test_enqueue_lifecycle_persistence_and_reload(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            store_path = os.path.join(tmpdir, 'queue.json')
            src_flv = _write_nonempty(os.path.join(tmpdir, 'rec1.flv'))
            out_mp4 = os.path.join(tmpdir, 'rec1.mp4')

            store = PostprocessQueueStore(store_path)
            item = store.enqueue(room_id=1001, source_path=src_flv)
            self.assertEqual(item.status, PostprocessTaskStatus.PENDING.value)

            proc_item = store.mark_processing(src_flv, room_id=1001)
            self.assertEqual(proc_item.status, PostprocessTaskStatus.PROCESSING.value)
            self.assertEqual(proc_item.attempts, 1)

            done_item = store.mark_completed(src_flv, result_path=out_mp4)
            self.assertEqual(done_item.status, PostprocessTaskStatus.COMPLETED.value)
            self.assertEqual(done_item.result_path, out_mp4)

            reloaded = PostprocessQueueStore(store_path)
            loaded_item = reloaded.get_item(item.id)
            self.assertIsNotNone(loaded_item)
            self.assertEqual(loaded_item.status, PostprocessTaskStatus.COMPLETED.value)
            self.assertEqual(loaded_item.result_path, out_mp4)

    def test_recover_for_room_requeues_valid_processing_and_cleans_stale_part(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            store_path = os.path.join(tmpdir, 'queue.json')
            m4s = _write_nonempty(os.path.join(tmpdir, 'live.m4s'))
            _write_nonempty(os.path.join(tmpdir, 'live.m3u8'), b'#EXTM3U\n#EXT-X-ENDLIST\n')
            part_mp4 = _write_nonempty(os.path.join(tmpdir, 'live.part.mp4'))

            store = PostprocessQueueStore(store_path)
            store.enqueue(room_id=2002, source_path=m4s)
            store.mark_processing(m4s, room_id=2002)

            recovered = store.recover_for_room(2002)
            self.assertEqual(len(recovered), 1)
            self.assertEqual(recovered[0].status, PostprocessTaskStatus.PENDING.value)
            self.assertFalse(os.path.exists(part_mp4))

    def test_recover_for_room_skips_missing_source_and_missing_m3u8(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            store_path = os.path.join(tmpdir, 'queue.json')
            missing_flv = os.path.join(tmpdir, 'gone.flv')
            m4s_no_m3u8 = _write_nonempty(os.path.join(tmpdir, 'orphan.m4s'))

            store = PostprocessQueueStore(store_path)
            store.enqueue(room_id=3003, source_path=missing_flv)
            store.enqueue(room_id=3003, source_path=m4s_no_m3u8)

            recovered = store.recover_for_room(3003)
            self.assertEqual(recovered, [])

            item_flv = store.get_item(missing_flv)
            item_m4s = store.get_item(m4s_no_m3u8)
            self.assertEqual(item_flv.status, PostprocessTaskStatus.SKIPPED.value)
            self.assertEqual(item_m4s.status, PostprocessTaskStatus.SKIPPED.value)

    def test_get_protected_paths_includes_source_playlist_and_part_for_active_only(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            store_path = os.path.join(tmpdir, 'queue.json')
            active_m4s = _write_nonempty(os.path.join(tmpdir, 'active.m4s'))
            done_flv = _write_nonempty(os.path.join(tmpdir, 'done.flv'))

            store = PostprocessQueueStore(store_path)
            store.enqueue(room_id=4004, source_path=active_m4s)
            store.enqueue(room_id=4004, source_path=done_flv)
            store.mark_completed(done_flv)

            protected = {
                os.path.normcase(os.path.abspath(p))
                for p in store.get_protected_paths()
            }
            expected = {
                os.path.normcase(os.path.abspath(os.path.join(tmpdir, 'active.m4s'))),
                os.path.normcase(os.path.abspath(os.path.join(tmpdir, 'active.m3u8'))),
                os.path.normcase(os.path.abspath(os.path.join(tmpdir, 'active.part.mp4'))),
            }
            self.assertEqual(protected, expected)

    def test_prepare_retry_transitions_failed_and_rejects_invalid_states(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            store_path = os.path.join(tmpdir, 'queue.json')
            flv_ok = _write_nonempty(os.path.join(tmpdir, 'retry_ok.flv'))
            stale_part = _write_nonempty(os.path.join(tmpdir, 'retry_ok.part.mp4'))
            flv_done = _write_nonempty(os.path.join(tmpdir, 'already_done.flv'))
            flv_missing = os.path.join(tmpdir, 'missing.flv')

            store = PostprocessQueueStore(store_path)
            item_ok = store.enqueue(room_id=5005, source_path=flv_ok)
            store.mark_failed(flv_ok, 'ffmpeg exited 1')

            retried, err = store.prepare_retry(item_ok.id)
            self.assertIsNone(err)
            self.assertIsNotNone(retried)
            self.assertEqual(retried.status, PostprocessTaskStatus.PENDING.value)
            self.assertEqual(retried.error, '')
            self.assertFalse(os.path.exists(stale_part))

            # Reject completed item
            item_done = store.enqueue(room_id=5005, source_path=flv_done)
            store.mark_completed(flv_done)
            res_done, err_done = store.prepare_retry(item_done.id)
            self.assertIsNone(res_done)
            self.assertIn('completed', err_done.lower())

            # Missing source transitions failed item to skipped
            item_missing = store.enqueue(room_id=5005, source_path=flv_missing)
            store.mark_failed(flv_missing, 'io error')
            res_missing, err_missing = store.prepare_retry(item_missing.id)
            self.assertIsNone(res_missing)
            self.assertIn('unavailable', err_missing.lower())
            self.assertEqual(
                store.get_item(item_missing.id).status,
                PostprocessTaskStatus.SKIPPED.value,
            )

    def test_corrupt_json_backs_up_and_recovers_cleanly(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            store_path = os.path.join(tmpdir, 'queue.json')
            with open(store_path, 'w', encoding='utf-8') as f:
                f.write('{corrupt-json')

            store = PostprocessQueueStore(store_path)
            self.assertEqual(store.list_items(), [])

            backups = [
                name for name in os.listdir(tmpdir) if name.startswith('queue.json.corrupt.')
            ]
            self.assertEqual(len(backups), 1)


if __name__ == '__main__':
    unittest.main()

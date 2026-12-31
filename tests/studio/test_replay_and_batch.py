import csv
import io
import zipfile
from pathlib import Path

import pytest

from studio import batch, generation, history


def test_snapshot_replays_after_original_files_are_removed(tmp_path, wav_factory):
    prompt = wav_factory(tmp_path / "speaker.wav", freq=230)
    emotion = wav_factory(tmp_path / "emotion.wav", freq=270)
    data_dir = tmp_path / "data"
    inference = {
        "spk_audio_prompt": str(prompt), "emo_audio_prompt": str(emotion),
        "lang": "JA", "duration_factor": 1.25, "emo_alpha": 0.4,
        "max_text_tokens_per_segment": 100, "temperature": 0.7, "do_sample": True,
    }
    snapshot = generation.capture(data_dir, "2.5", inference, "mp3", True, False)
    assert generation.capture(data_dir, "2.5", inference, "mp3", True, False) == snapshot
    assert len(list((data_dir / "replay-audio").iterdir())) == 2

    original = prompt.read_bytes(), emotion.read_bytes()
    prompt.unlink()
    emotion.unlink()
    restored = generation.restore(data_dir, snapshot, "2.5", "こんにちは")
    assert Path(restored["spk_audio_prompt"]).read_bytes() == original[0]
    assert Path(restored["emo_audio_prompt"]).read_bytes() == original[1]
    assert restored["duration_factor"] == 1.25
    assert restored["temperature"] == 0.7
    assert restored["lang"] == "JA"
    assert restored["text"] == "こんにちは"
    assert snapshot["format"] == "mp3" and snapshot["normalize_loudness"]

    item = generation.record(
        data_dir, source="ui", text="こんにちは", mode="1",
        output=tmp_path / "result.mp3", seed=0, snapshot=snapshot,
    )
    assert history.find(data_dir, item["id"]) == item
    with pytest.raises(ValueError, match="2.5"):
        generation.restore(data_dir, snapshot, "2", "こんにちは")
    Path(restored["emo_audio_prompt"]).unlink()
    with pytest.raises(ValueError, match="情感参考音频已丢失"):
        generation.restore(data_dir, snapshot, "2.5", "こんにちは")


def test_batch_failure_retry_and_edit_preserve_unaffected_results(tmp_path):
    playlist = batch.create(tmp_path, ["第一句", "第二句", "第三句"], {}, "0", 17, tmp_path)
    attempted = []

    def first_attempt(row):
        attempted.append(row["id"])
        if row["id"] == "2":
            raise RuntimeError("模拟失败")
        return tmp_path / (row["id"] + ".wav")

    list(batch.generate_rows(
        tmp_path, playlist, playlist["rows"], use_new_seed=False, render=first_attempt,
    ))
    stored = batch.load(tmp_path, playlist["id"])
    assert attempted == ["1", "2", "3"]
    assert [row["status"] for row in stored["rows"]] == ["completed", "failed", "completed"]
    assert stored["rows"][1]["error"] == "模拟失败"
    before = [dict(stored["rows"][index]) for index in (0, 2)]

    targets = batch.rows_to_run(stored, [], "failed")
    assert [row["id"] for row in targets] == ["2"]
    list(batch.generate_rows(
        tmp_path, stored, targets, use_new_seed=False, render=lambda row: tmp_path / "retry.wav",
    ))
    stored = batch.load(tmp_path, playlist["id"])
    assert [stored["rows"][index] for index in (0, 2)] == before
    second = stored["rows"][1]
    assert second["result"]["seed"] == 17
    batch.edit(second, "改过的第二句")
    batch.save(tmp_path, stored)
    assert second["status"] == "pending"
    assert second["result"]["text"] == "第二句"
    assert batch.choices(tmp_path)[0][1] == playlist["id"]


def test_batch_recovers_an_interrupted_line_with_its_seed(tmp_path, monkeypatch):
    monkeypatch.setattr(generation.secrets, "randbits", lambda bits: 1234)
    playlist = batch.create(tmp_path, ["重试这句"], {}, "0", -1, tmp_path)
    attempts = batch.generate_rows(
        tmp_path, playlist, playlist["rows"], use_new_seed=False,
        render=lambda row: tmp_path / "complete.wav",
    )
    assert next(attempts)["status"] == "running"
    attempts.close()

    stored = batch.load(tmp_path, playlist["id"])
    targets = batch.rows_to_run(stored, [], "failed")
    assert len(targets) == 1 and targets[0]["seed"] == 1234
    monkeypatch.setattr(generation.secrets, "randbits", lambda bits: 9876)
    list(batch.generate_rows(
        tmp_path, stored, targets, use_new_seed=False, render=lambda row: tmp_path / "complete.wav",
    ))
    assert stored["rows"][0]["result"]["seed"] == 1234
    list(batch.generate_rows(
        tmp_path, stored, targets, use_new_seed=True, render=lambda row: tmp_path / "variant.wav",
    ))
    assert stored["rows"][0]["result"]["seed"] == 9876



def test_csv_batch_keeps_roles_line_ids_and_output_after_pause(tmp_path):
    from studio import output, output_migration

    csv_path = tmp_path / "script.csv"
    csv_path.write_text('编号,角色,台词,语言\n037,旁白,"第一句，带逗号",ZH\n038,主角,Second line,EN\n',
                        encoding="utf-8-sig")
    script = batch.read_script(csv_path)
    roles = {
        "旁白": {"settings": {"inference": {"lang": "ZH"}}, "mode": "0", "seed": 42},
        "主角": {"settings": {"inference": {"lang": "ZH"}}, "mode": "1", "seed": 55},
    }
    item = batch.create(tmp_path, [row["text"] for row in script], roles["旁白"]["settings"], "0", 42,
                        tmp_path / "outputs", use_default_output=True, project="第3集", script=script, roles=roles)
    folder = batch.output_folder(tmp_path, item)
    item["run"] = {"remaining": ["037", "038"], "new_seed": False}
    paused = False

    def render(row):
        nonlocal paused
        path = output.make_output_path(tmp_path, str(folder), "wav", line_id=row["id"])
        path.write_bytes(b"audio")
        paused = True
        return path

    list(batch.generate_rows(tmp_path, item, item["rows"], use_new_seed=False, render=render,
                             should_pause=lambda: paused, remember_run=True))
    restored = batch.load(tmp_path, item["id"])
    first, second = restored["rows"]
    assert restored["run"]["remaining"] == ["038"]
    assert (first["status"], second["status"]) == ("completed", "pending")
    assert first["seed"] == 42 and first["text"] == "第一句，带逗号"
    assert Path(first["result"]["path"]).name == "台词_037.wav"
    assert batch.row_settings(restored, second) == ({"inference": {"lang": "EN"}}, "1")
    assert output.make_output_path(tmp_path, str(folder), "wav", line_id="037").name == "台词_037.v2.wav"
    assert output_migration.plan(tmp_path, "moved")["groups"][0]["audio"] == 1
    remaining = batch.selected_rows(restored, restored["run"]["remaining"])
    list(batch.generate_rows(tmp_path, restored, remaining, use_new_seed=False, render=render, remember_run=True))
    finished = batch.load(tmp_path, item["id"])
    assert "run" not in finished and finished["rows"][1]["seed"] == 55
    assert finished["rows"][1]["status"] == "completed"


def test_history_preserves_old_project_takes_and_favorites(tmp_path, monkeypatch):
    monkeypatch.setattr(history, "MAX_ENTRIES", 2)
    archived = history.add_entry(tmp_path, {"text": "补录", "project": "第三集", "voice_preset": "旁白", "row_id": "037"})
    favorite = history.add_entry(tmp_path, {"text": "要保留的定稿"})
    history.annotate(tmp_path, favorite["id"], favorite=True)
    for content in ("台词一", "台词二", "台词三"):
        history.add_entry(tmp_path, {"text": content})
    assert history.search(tmp_path, query="037", project="第三", role="旁") == [archived]
    assert [item["id"] for item in history.search(tmp_path, favorites=True)] == [favorite["id"]]
    assert len(history.recent(tmp_path, 10)) == 4



def test_revision_preserves_takes_and_exports_selected_audio_in_csv_order(tmp_path, wav_factory):
    from studio import output

    settings = {"format": "wav", "inference": {"lang": "ZH"}}
    roles = {"甲": {"settings": settings, "mode": "0", "seed": 7}}
    initial = [{"id": "037", "role": "甲", "text": "第一句"},
               {"id": "038", "role": "甲", "text": "第二句"},
               {"id": "039", "role": "甲", "text": "要移除的一句"}]
    item = batch.create(tmp_path, [row["text"] for row in initial], settings, "0", 7, tmp_path / "audio",
                        project="第三集", script=initial, roles=roles)
    folder = batch.output_folder(tmp_path, item)

    def render(row):
        path = output.make_output_path(tmp_path, str(folder), "wav", line_id=row["id"])
        return wav_factory(path, seconds=0.15)

    list(batch.generate_rows(tmp_path, item, item["rows"], use_new_seed=False, render=render))
    first = item["rows"][0]
    original_path = Path(first["result"]["path"])
    list(batch.generate_rows(tmp_path, item, [first], use_new_seed=False, render=render))
    assert Path(first["result"]["path"]).name == "台词_037.v2.wav"
    batch.choose_take(tmp_path, item, first, str(original_path))
    original_path.with_suffix(".srt").write_text("已校对的字幕", encoding="utf-8")
    list(batch.generate_rows(tmp_path, item, [first], use_new_seed=False, render=render))
    assert first["result"]["path"] == str(original_path)
    assert len(first["takes"]) == 3

    revision = [{"id": "038", "role": "甲", "text": "修订后的第二句"}, initial[0],
                {"id": "040", "role": "乙", "text": "新增的一句", "lang": "EN"}]
    original_id = item["id"]
    result = batch.update_script(tmp_path, item, revision, {"乙": roles["甲"]})
    assert result == {"added": 1, "removed": 1, "changed": 1, "unchanged": 1}
    item = batch.load(tmp_path, original_id)
    assert batch.output_folder(tmp_path, item) == folder
    assert [row["id"] for row in item["rows"]] == ["038", "037", "040"]
    assert item["removed_rows"][0]["id"] == "039"
    with pytest.raises(ValueError, match="没有当前成品"):
        batch.export_delivery(tmp_path, item)
    with pytest.raises(ValueError, match="当前脚本不同"):
        batch.choose_take(tmp_path, item, item["rows"][0], item["rows"][0]["result"]["path"])

    list(batch.generate_rows(tmp_path, item, batch.rows_to_run(item, [], "pending"),
                             use_new_seed=False, render=render))
    aligned = []

    def add_subtitles(path, language, text):
        aligned.append((language, text))
        return {"srt": text, "alignment": "script_estimated"}

    with zipfile.ZipFile(batch.export_delivery(tmp_path, item, add_subtitles=add_subtitles)) as archive:
        content = archive.read("交付清单.csv").decode("utf-8-sig")
        manifest = list(csv.DictReader(io.StringIO(content)))
        assert [row["编号"] for row in manifest] == ["038", "037", "040"]
        assert [row["字幕时间"] for row in manifest] == ["估算", "已有字幕", "估算"]
        assert archive.read(manifest[1]["音频"]) == original_path.read_bytes()
        assert archive.read(manifest[1]["字幕"]).decode() == "已校对的字幕"
    assert aligned == [("ZH", "修订后的第二句"), ("EN", "新增的一句")]


def test_batch_reuses_reserved_output_after_interruption(tmp_path, wav_factory):
    from studio import output

    settings = {"format": "wav", "inference": {"lang": "ZH"}}
    item = batch.create(tmp_path, ["处理中断"], settings, "0", -1, tmp_path / "renders")
    prepared = []

    def prepare(row):
        filename = output.make_output_path(tmp_path, item["output_dir"], "wav", line_id=row["id"])
        prepared.append(filename)
        return filename

    wav = wav_factory(tmp_path / "synth.wav")

    def interrupted(row):
        output.export_audio_atomic(wav, row["attempt"]["path"], "wav")
        raise SystemExit

    with pytest.raises(SystemExit):
        list(batch.generate_rows(tmp_path, item, item["rows"], use_new_seed=True, prepare=prepare, render=interrupted))
    reopened = batch.load(tmp_path, item["id"])
    running = reopened["rows"][0]
    seed = running["seed"]

    def recover(row):
        assert Path(row["attempt"]["path"]).read_bytes() == wav.read_bytes()
        return row["attempt"]["path"]

    list(batch.generate_rows(tmp_path, reopened, [running], use_new_seed=True, prepare=prepare, render=recover))
    assert running["status"] == "completed"
    assert running["seed"] == seed and "attempt" not in running
    assert len(prepared) == 1 and list((tmp_path / "renders").iterdir()) == prepared

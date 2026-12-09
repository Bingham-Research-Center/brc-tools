"""Tests for load_config_urls and send_json_to_all fan-out semantics."""

import os
from unittest import mock

import pytest

from brc_tools.download import push_data


VALID_KEY = "a" * 32


@pytest.fixture
def env_clear(monkeypatch):
    monkeypatch.delenv("BASINWX_API_URLS", raising=False)
    monkeypatch.setenv("DATA_UPLOAD_API_KEY", VALID_KEY)
    return monkeypatch


class TestLoadConfigUrls:
    def test_env_var_wins(self, env_clear, tmp_path, monkeypatch):
        env_clear.setenv("BASINWX_API_URLS", "https://a.example, https://b.example/")
        monkeypatch.setattr(os.path, "expanduser", lambda p: str(tmp_path) if p == "~" else p)
        api_key, urls = push_data.load_config_urls()
        assert api_key == VALID_KEY
        assert urls == ["https://a.example", "https://b.example"]

    def test_plural_file_falls_back(self, env_clear, tmp_path, monkeypatch):
        config_dir = tmp_path / ".config" / "ubair-website"
        config_dir.mkdir(parents=True)
        (config_dir / "website_urls").write_text("https://one.example,https://two.example\n")
        monkeypatch.setattr(os.path, "expanduser", lambda p: str(tmp_path) if p == "~" else p)
        api_key, urls = push_data.load_config_urls()
        assert urls == ["https://one.example", "https://two.example"]

    def test_singular_file_back_compat(self, env_clear, tmp_path, monkeypatch):
        config_dir = tmp_path / ".config" / "ubair-website"
        config_dir.mkdir(parents=True)
        (config_dir / "website_url").write_text("https://only.example\n")
        monkeypatch.setattr(os.path, "expanduser", lambda p: str(tmp_path) if p == "~" else p)
        api_key, urls = push_data.load_config_urls()
        assert urls == ["https://only.example"]

    def test_missing_api_key_raises(self, monkeypatch):
        monkeypatch.delenv("DATA_UPLOAD_API_KEY", raising=False)
        with pytest.raises(ValueError, match="DATA_UPLOAD_API_KEY"):
            push_data.load_config_urls()

    def test_wrong_length_key_raises(self, monkeypatch):
        monkeypatch.setenv("DATA_UPLOAD_API_KEY", "short")
        with pytest.raises(ValueError, match="32-128 hex"):
            push_data.load_config_urls()

    def test_rotated_64_hex_key_accepted(self, monkeypatch):
        # 2026-08-13 rotation issued a 64-hex key; the old len==32 assert
        # stalled every upload tick until relaxed.
        monkeypatch.setenv("DATA_UPLOAD_API_KEY", "ab12" * 16)
        monkeypatch.setenv("BASINWX_API_URLS", "https://a.example")
        api_key, _ = push_data.load_config_urls()
        assert api_key == "ab12" * 16

    def test_key_whitespace_stripped(self, monkeypatch):
        monkeypatch.setenv("DATA_UPLOAD_API_KEY", f"  {'c' * 32}\n")
        monkeypatch.setenv("BASINWX_API_URLS", "https://a.example")
        api_key, _ = push_data.load_config_urls()
        assert api_key == "c" * 32

    @pytest.mark.parametrize("bad", ["g" * 32, "a" * 31, "a" * 129])
    def test_non_hex_or_out_of_range_rejected(self, monkeypatch, bad):
        monkeypatch.setenv("DATA_UPLOAD_API_KEY", bad)
        with pytest.raises(ValueError, match="32-128 hex"):
            push_data.load_config_urls()

    def test_no_source_raises(self, env_clear, tmp_path, monkeypatch):
        monkeypatch.setattr(os.path, "expanduser", lambda p: str(tmp_path) if p == "~" else p)
        with pytest.raises(FileNotFoundError):
            push_data.load_config_urls()


class TestSendJsonToAll:
    def test_empty_urls_raise(self, tmp_path):
        fpath = tmp_path / "x.json"
        fpath.write_text("{}")
        with pytest.raises(ValueError):
            push_data.send_json_to_all([], str(fpath), "observations", VALID_KEY)

    def test_primary_and_mirror_both_ok(self, tmp_path):
        fpath = tmp_path / "x.json"
        fpath.write_text("{}")
        with mock.patch.object(push_data, "_post_json_to_url", return_value=True) as m:
            results = push_data.send_json_to_all(
                ["https://a", "https://b"], str(fpath), "observations", VALID_KEY
            )
        assert results == {"https://a": True, "https://b": True}
        assert m.call_count == 2
        roles = [kw["role"] for _, kw in [(c.args, c.kwargs) for c in m.call_args_list]]
        assert roles == ["PRIMARY", "MIRROR"]

    def test_mirror_failure_is_non_fatal(self, tmp_path, capsys):
        fpath = tmp_path / "x.json"
        fpath.write_text("{}")
        with mock.patch.object(push_data, "_post_json_to_url", side_effect=[True, False]):
            results = push_data.send_json_to_all(
                ["https://primary", "https://mirror"], str(fpath), "observations", VALID_KEY
            )
        assert results == {"https://primary": True, "https://mirror": False}
        # The line the cron wrappers grep for, on stderr, one per file.
        (alert,) = [line for line in capsys.readouterr().err.splitlines()
                    if push_data.MIRROR_ALERT in line]
        assert "hosts=https://mirror file=x.json primary=https://primary ok" in alert

    def test_no_alert_when_every_host_took_the_file(self, tmp_path, capsys):
        fpath = tmp_path / "x.json"
        fpath.write_text("{}")
        with mock.patch.object(push_data, "_post_json_to_url", return_value=True):
            push_data.send_json_to_all(["https://a", "https://b"], str(fpath), "observations", VALID_KEY)
        captured = capsys.readouterr()
        assert push_data.MIRROR_ALERT not in captured.out + captured.err

    def test_every_failed_mirror_is_named_and_a_failed_primary_still_raises(self, tmp_path, capsys):
        fpath = tmp_path / "x.json"
        fpath.write_text("{}")
        with mock.patch.object(push_data, "_post_json_to_url", side_effect=[False, False, False]):
            with pytest.raises(RuntimeError, match="Primary upload"):
                push_data.send_json_to_all(["https://p", "https://m1", "https://m2"],
                                           str(fpath), "forecasts", VALID_KEY)
        assert (f"{push_data.MIRROR_ALERT} hosts=https://m1,https://m2 file=x.json "
                "primary=https://p failed") in capsys.readouterr().err

    def test_the_alert_word_is_the_one_the_wrappers_grep_for(self):
        assert push_data.MIRROR_ALERT == "ALERT_MIRROR_INCOMPLETE" == push_data.FanoutSession.ALERT

    def test_primary_failure_raises(self, tmp_path):
        fpath = tmp_path / "x.json"
        fpath.write_text("{}")
        with mock.patch.object(push_data, "_post_json_to_url", side_effect=[False, True]):
            with pytest.raises(RuntimeError, match="Primary upload"):
                push_data.send_json_to_all(
                    ["https://primary", "https://mirror"], str(fpath), "observations", VALID_KEY
                )


class TestLegacyCompat:
    def test_load_config_returns_primary(self, env_clear):
        env_clear.setenv("BASINWX_API_URLS", "https://primary.example,https://mirror.example")
        api_key, url = push_data.load_config()
        assert api_key == VALID_KEY
        assert url == "https://primary.example"

    def test_send_json_to_server_signature_unchanged(self, tmp_path):
        fpath = tmp_path / "x.json"
        fpath.write_text("{}")
        with mock.patch.object(push_data, "_post_json_to_url", return_value=True) as m:
            push_data.send_json_to_server("https://a.example", str(fpath), "observations", VALID_KEY)
        m.assert_called_once()


class TestFanoutSession:
    """The bundle semantics that would have caught the 2026-04-27 .dev outage.

    A mirror 413'd every ~1.5 MB run file and accepted the ~3 KB index that
    followed, so the index advertised files the host did not have and the job
    still exited 0. A session must (a) stop sending to a host after its first
    failure and (b) make a mirror failure audible.
    """

    @staticmethod
    def _files(tmp_path, n):
        paths = []
        for i in range(n):
            p = tmp_path / f"run_{i}.json"
            p.write_text("{}")
            paths.append(str(p))
        idx = tmp_path / "product_index.json"
        idx.write_text("{}")
        return paths, str(idx)

    def test_failed_host_is_skipped_for_the_rest_of_the_bundle(self, tmp_path, capsys):
        runs, index = self._files(tmp_path, 3)
        # Mirror rejects the very first run file; primary takes everything.
        def fake(url, fpath, file_data, api_key, *, role="PRIMARY"):
            return role == "PRIMARY"

        with mock.patch.object(push_data, "_post_json_to_url", side_effect=fake) as m:
            session = push_data.FanoutSession(["https://primary", "https://mirror"], VALID_KEY)
            for f in runs:
                session.send(f, "forecasts")
            session.send(index, "forecasts")
            sent = session.finish()

        # Primary got all four; mirror was abandoned after its first failure.
        assert sent == {"https://primary": 4, "https://mirror": 0}
        posted = [c.args[0] for c in m.call_args_list]
        assert posted.count("https://mirror") == 1, "mirror retried after failing"
        assert posted.count("https://primary") == 4

    def test_index_never_reaches_a_host_that_failed_a_run_file(self, tmp_path):
        runs, index = self._files(tmp_path, 2)

        def fake(url, fpath, file_data, api_key, *, role="PRIMARY"):
            return role == "PRIMARY"

        with mock.patch.object(push_data, "_post_json_to_url", side_effect=fake) as m:
            push_data.send_bundle_to_all(
                ["https://primary", "https://mirror"], runs + [index], "forecasts", VALID_KEY
            )

        # basename only: pytest's tmp_path is named after the test, which
        # itself contains "index".
        mirror_files = [os.path.basename(c.args[1])
                        for c in m.call_args_list if c.args[0] == "https://mirror"]
        assert mirror_files == ["run_0.json"], mirror_files
        assert not any("index" in f for f in mirror_files), (
            "mirror received an index for run files it rejected -- this is the "
            "exact shape of the four-month silent outage")

    def test_mirror_only_failure_alerts_on_stderr_but_does_not_raise(self, tmp_path, capsys):
        runs, index = self._files(tmp_path, 1)

        def fake(url, fpath, file_data, api_key, *, role="PRIMARY"):
            return role == "PRIMARY"

        with mock.patch.object(push_data, "_post_json_to_url", side_effect=fake):
            session = push_data.FanoutSession(["https://primary", "https://mirror"], VALID_KEY)
            session.send(runs[0], "forecasts")
            session.send(index, "forecasts")
            session.finish()  # must not raise: the primary is complete

        err = capsys.readouterr().err
        assert push_data.FanoutSession.ALERT in err
        assert "https://mirror" in err

    def test_primary_failure_raises_upload_incomplete(self, tmp_path):
        runs, index = self._files(tmp_path, 2)

        def fake(url, fpath, file_data, api_key, *, role="PRIMARY"):
            return role != "PRIMARY"

        with mock.patch.object(push_data, "_post_json_to_url", side_effect=fake):
            with pytest.raises(push_data.UploadIncomplete, match="bundle abandoned"):
                push_data.send_bundle_to_all(
                    ["https://primary", "https://mirror"], runs + [index],
                    "forecasts", VALID_KEY
                )

    def test_all_healthy_sends_everything_everywhere(self, tmp_path, capsys):
        runs, index = self._files(tmp_path, 3)
        with mock.patch.object(push_data, "_post_json_to_url", return_value=True):
            sent = push_data.send_bundle_to_all(
                ["https://primary", "https://mirror"], runs + [index], "forecasts", VALID_KEY
            )
        assert sent == {"https://primary": 4, "https://mirror": 4}
        assert push_data.FanoutSession.ALERT not in capsys.readouterr().err

    def test_empty_urls_raise(self):
        with pytest.raises(ValueError):
            push_data.FanoutSession([], VALID_KEY)

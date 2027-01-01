from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from fakes import FakeOllama

SAMPLES = Path(__file__).resolve().parent.parent / "manthan" / "samples"


@pytest.fixture()
def home(tmp_path, monkeypatch):
    h = tmp_path / "home"
    h.mkdir()
    monkeypatch.setenv("MANTHAN_HOME", str(h))
    return h


@pytest.fixture()
def samples(tmp_path):
    dst = tmp_path / "samples"
    shutil.copytree(SAMPLES, dst)
    return dst


def _swap_ollama(core, fake):
    core.ollama = fake
    core.indexer.ollama = fake
    core.searcher.ollama = fake
    core.brain.ollama = fake
    core.service.client = fake
    return core


@pytest.fixture()
def core(home):
    from manthan.core import Core

    c = Core(home)
    c.settings.set("chat_model", "qwen3:1.7b")
    c.settings.set("embed_model", "nomic-embed-text")
    c.settings.set("start_ollama", False)
    c.settings.set("number_style", "international")
    _swap_ollama(c, FakeOllama())
    yield c
    c.close()


@pytest.fixture()
def loaded(core, samples):
    core.indexer.add_source(str(samples))
    core.indexer.scan()
    core.indexer.embed_pending()
    return core

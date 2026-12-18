import notes


def test_add_then_list(tmp_path, monkeypatch):
    monkeypatch.setattr(notes, "STORE", tmp_path / "notes.json")
    notes.add("buy milk")
    notes.add("call mum")
    assert [n["text"] for n in notes.load()] == ["buy milk", "call mum"]
    assert [n["id"] for n in notes.load()] == [1, 2]

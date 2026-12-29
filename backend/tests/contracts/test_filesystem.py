def test_browsing_and_previews(client, project_dir):
    root = str(project_dir)
    assert "places" in client.get("/api/v1/fs/roots").json()
    text = project_dir / "note.txt"
    text.write_bytes(b"hello")
    (project_dir / ".secret").touch()
    image = project_dir / "image.png"
    image.write_bytes(b"\x89PNG\r\n\x1a\n")
    listing = client.get("/api/fs/list", params={"path": root}).json()
    assert listing["allowed"]
    assert [entry["name"] for entry in listing["entries"]] == ["image.png", "note.txt"]
    assert listing["hidden_count"] == 1
    assert client.get("/api/fs/list", params={"path": root, "hidden": True}).json()["total"] == 3
    assert client.get("/api/fs/resolve", params={"path": str(text)}).json() == {
        "path": str(text),
        "dir": False,
        "parent": root,
    }
    assert client.get("/api/fs/preview", params={"path": str(text)}).json()["content"] == "hello"
    assert client.get("/api/fs/preview", params={"path": str(image)}).json()["kind"] == "image"
    response = client.get("/api/file", params={"path": str(image)})
    assert response.headers["content-type"] == "image/png"
    assert response.content == image.read_bytes()

# The CLI uses only the Python standard library

Every orchestrator serves its bundled `sensectl` as a single-file zipapp, and both people and agents download and run
that file on whatever machine they are at, often one where they cannot or should not install packages. A zipapp
carries no compiled extensions, and a dependency would have to be vendored into it or installed beside it, so
`sensectl` uses only the standard library: HTTP over `urllib` and `http.client`, Keycloak flows by hand, and
`pyproject.toml` declares no dependencies. The cost is code a library would otherwise supply, such as the OAuth grants
in `sensectl/keycloak.py` and the origin-locked request handling in `sensectl/http_client.py`.

## Considered options

An HTTP or OAuth library (`requests`, `httpx`, `authlib`) would shrink `keycloak.py` and `http_client.py`, but it would
turn the download-and-run zipapp into an install step, and pure-Python vendoring still pins the CLI to that library's
own Python floor and security updates.

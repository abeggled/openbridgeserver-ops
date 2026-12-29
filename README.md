# openbridgeserver-ops

Kanal-Manifest-Repo für [openbridgeserver](https://github.com/open-bridge-project/openbridgeserver).
Implementiert Phase 2 von [#655](https://github.com/open-bridge-project/openbridgeserver/issues/655)
([#945](https://github.com/open-bridge-project/openbridgeserver/issues/945)), kanalbasierte
Updates für Docker- und LXC-Artefakte; die Kanäle sind seit
[#1639](https://github.com/open-bridge-project/openbridgeserver/issues/1639) einer Art von Build zugeordnet.

## Kanäle

| Kanal | Inhalt | Befüllt durch |
|---|---|---|
| `canary` | die letzte Nightly (`nightly-YYYYMMDD`) | `nightly-docker.yml` und `nightly-lxc.yml` im Hauptrepo |
| `staging` | der letzte Release Candidate (`YYYY.M.P-RC<N>`) | `release.yml` und `lxc-template.yml` bei einem RC-Tag |
| `stable` | das letzte Release (`YYYY.M.P`) | dieselben beiden Workflows bei einem Release-Tag. Der Tag ist die Freigabe. |

Ein RC oder eine Nightly kommt nie nach `stable`, eine Nightly nie nach `staging`, und ein Kanal
geht nie auf eine ältere Version zurück: Ein Patch-Release einer älteren Linie wird veröffentlicht,
`stable` bleibt aber auf dem neueren Release. Das prüft `tools/ops_manifest_patch.py` im Hauptrepo
beim Schreiben; `tests/test_channels.py` prüft hier jeden Stand von `main`.

Jeder Kanal hat eine Manifest-Datei unter `channels/<kanal>.json`:

```json
{
  "channel": "stable",
  "version": "2027.1.0",
  "docker": {
    "image": "ghcr.io/open-bridge-project/openbridgeserver",
    "digest": "sha256:...",
    "version": "2027.1.0"
  },
  "lxc": {
    "version": "2027.1.0",
    "asset_url": "https://github.com/open-bridge-project/openbridgeserver/releases/download/2027.1.0/openbridgeserver-app-bundle_2027.1.0.tar.gz",
    "sha256": "..."
  },
  "promoted_at": "2027-01-15T10:00:00Z",
  "promoted_by": "starwarsfan"
}
```

Solange ein Kanal noch keine Version hat, sind `version`, `docker`, `lxc`, `promoted_at` und
`promoted_by` `null`. `obs-update --channel=<name>` bricht in diesem Fall mit einer klaren
Fehlermeldung ab, statt eine leere oder fehlerhafte Installation zu versuchen.

`docker` ist für Docker-Compose-Setups gedacht, die per Digest pullen
(`docker pull <image>@<digest>`), `lxc` liest `obs-update` auf LXC-Installationen. Jeder Build
schreibt die beiden Blöcke nacheinander, jeweils mit seiner Version. Dazwischen nennt `version`
schon den neuen Build, ein Block noch den alten; `obs-update` installiert einen solchen Kanal nicht,
sondern meldet, dass er gerade aktualisiert wird.

## Nutzungsstatistik

Unter `stats/` liegt die zusammengefasste, anonyme Nutzungsstatistik der Installationen, die ihr
zugestimmt haben ([openbridgeserver#1235](https://github.com/open-bridge-project/openbridgeserver/issues/1235)):
`stats/latest.json` und ein Stand pro Tag als `stats/YYYY-MM-DD.json`. Ein täglicher Lauf auf dem
Server sammelt die Zahlen über den Telemetrie-Container und veröffentlicht sie mit
[`scripts/publish_stats.py`](scripts/publish_stats.py). Das Skript prüft den Export vor dem Commit
und Push auf `main`. Scheitert die Prüfung, bleiben die zuletzt veröffentlichten Dateien erhalten.
Jeder Lauf verwendet einen temporären Checkout des aktuellen `origin/main`. Nach einem
fehlgeschlagenen Push kann der Job erneut ausgeführt werden, auch wenn `main` inzwischen
einen Kanal-Commit erhalten hat.

Die Zahlen umfassen die letzten 90 Tage; `active_7d` und `active_30d` zählen Installationen, die
sich in diesem Zeitraum gemeldet haben. Werte mit weniger als fünf Installationen stehen
zusammengefasst unter `other`. Installations-IDs werden nicht veröffentlicht; ein Test prüft das.

## Automatisches Schreiben

Die Workflows des Hauptrepos schreiben über die Composite Action
`.github/actions/update-ops-manifest` direkt auf `main` dieses Repos. Sie authentifizieren sich mit
einem Deploy Key dieses Repos (Secret `OPS_REPO_DEPLOY_KEY` im Hauptrepo, siehe Setup). Ohne das
Secret überspringen sie den Schritt.

## Rollback

Manuell über **Actions → Roll back channel → Run workflow** in diesem Repo
(`.github/workflows/rollback.yml`), für `canary`, `staging` und `stable`:

- `ref` leer: Der Workflow nimmt den neuesten früheren Stand von `channels/<kanal>.json`, in dem
  beide Blöcke zur selben, anderen Version gehören, also den vorherigen vollständigen Build.
  Der direkt vorherige Commit ist meist der halb geschriebene Zwischenstand desselben Builds.
- `ref` gesetzt: genau dieser Stand (Git-SHA oder Tag), sofern er vollständig ist und in den Kanal
  gehört.

Der nächste Build derselben Art überschreibt den Kanal wieder. Der Workflow committet mit dem
Standard-`GITHUB_TOKEN` direkt auf `main`, ein weiteres Secret ist nicht nötig.

## Setup-Checkliste (einmalig, manuell)

1. Deploy Key mit Schreibrecht für dieses Repo anlegen (Settings → Deploy keys → Add deploy key,
   „Allow write access“). Deploy Keys müssen in der Organisation erlaubt sein.
2. Den privaten Schlüssel als Repository-Secret `OPS_REPO_DEPLOY_KEY` im Hauptrepo
   `open-bridge-project/openbridgeserver` hinterlegen (Settings → Secrets and variables → Actions).
3. Für die Nutzungsstatistik: auf dem Server einen Deploy Key mit Schreibrecht für dieses Repo
   anlegen. Vor dem ersten Lauf als Benutzer, unter dem der Cronjob läuft, die Git-Identität
   im Deployment-Checkout von `main` setzen. Name und E-Mail sind Beispiele für die Statistik-Commits.

   ```sh
   git -C /pfad/openbridgeserver-ops config --local user.name "OBS Telemetrie"
   git -C /pfad/openbridgeserver-ops config --local user.email "obs-telemetry@example.invalid"
   ```

   Danach den täglichen Lauf für diesen Benutzer einrichten, zum Beispiel
   `17 3 * * * python3 /pfad/openbridgeserver-ops/scripts/publish_stats.py`.
   Der Telemetrie-Container heisst standardmässig `telemetry`. Bei einem anderen Namen
   `TELEMETRY_CONTAINER` setzen. Einen bestehenden Cron-Eintrag für `telemetry/daily.sh`
   aus `openbridge-www` durch diesen Eintrag ersetzen.
4. Optional: Branch Protection auf `main` in diesem Repo aktivieren, Required Status Check =
   der `test`-Job aus `.github/workflows/test.yml`.

# Code signing policy

**Status: preparing an application to the SignPath Foundation. `VideoHelper.exe` is not Authenticode-signed yet.** Windows may show "Unknown publisher". This page will be updated when that changes.

If the application is accepted, Windows releases will use free code signing provided by [SignPath.io](https://signpath.io), certificate by [SignPath Foundation](https://signpath.org).

## Scope

Only `VideoHelper.exe`, built from this repository ([MIT license](../LICENSE)) by GitHub Actions. Nothing built on a personal computer is released or signed. The browser script and the Android app are not covered; the Android app is signed with its own key.

## Roles

| Role | Who |
|---|---|
| Author, committer | [dadanny1122](https://github.com/dadanny1122) |
| Reviewer of outside contributions | [dadanny1122](https://github.com/dadanny1122) |
| Approver of every signing request | [dadanny1122](https://github.com/dadanny1122) |

This is a one-person project. Changes are written with the help of an AI assistant (Claude; see the commit trailers) and are merged and released only by the maintainer. Multi-factor authentication is enabled on the maintainer's GitHub account.

## How a release is built

1. The version changes on `main`; [`build.yml`](../.github/workflows/build.yml) runs on GitHub-hosted runners.
2. Dependencies are pinned by version and SHA-256. FFmpeg is compiled from source at a pinned commit. Known vulnerabilities block the release.
3. Tests run on Windows, including a check that the program only contacts the hosts listed in [SECURITY.md](../SECURITY.md).
4. Building, attesting and publishing are separate jobs, and each one re-checks the file hashes.
5. Every release has a build provenance attestation: `gh attestation verify VideoHelper.exe -R dadanny1122/video-helper --signer-workflow dadanny1122/video-helper/.github/workflows/build.yml --source-ref refs/heads/main --deny-self-hosted-runners`

## What the program does

A download manager for video sites. The supported sites are adult video sites, and the program is for adults. It does not break DRM or decrypt protected video, and does not offer downloads on paid platforms. It has no installer: to remove it, delete the EXE and `%APPDATA%\VideoHelper`.

## Privacy

There is no server, account, telemetry or advertising. The program contacts only the hosts listed in [SECURITY.md](../SECURITY.md), which also says what is sent, when, and how to turn it off.

## Reporting a problem

Open an [issue](https://github.com/dadanny1122/video-helper/issues). If a signed file turns out to be harmful, the release will be withdrawn and SignPath informed.

# AP-EYE

AP-EYE는 자체 API를 운영하는 조직을 위한 오픈소스 API 보안 플랫폼입니다.<br />
API를 목록화하고 트래픽의 이상 징후를 찾으며 AI로 취약점을 검사하는 기능을 개발합니다. <br />
보안 인력이나 예산이 부족한 조직도 놓친 위험을 일찍 발견해 정보 유출 전에 고칠 수 있도록 돕는 것이 목표입니다.

# AP-EYE team_hub

AP-EYE(CCIT-2) 팀의 코드, 연구 문서, 피드백, 회의 기록을 모으는 단일 저장소다.
노션 대신 여기가 원본이다. 작업 규칙은 [`AGENTS.md`](AGENTS.md), Git 규칙은 [`CONTRIBUTING.md`](CONTRIBUTING.md).

## 폴더

| 폴더 | 내용 |
|---|---|
| [`src/`](src/) | 팀 코드 |
| [`docs/`](docs/) | 연구 문서, 논문, 데이터셋, akto 리서치 |
| [`review/`](review/) | 교수 피드백 |
| [`discussion/`](discussion/) | 회의록, 브리핑, 결정 기록 |
| [`arch/`](arch/) | 아키텍처 설계와 다이어그램 |
| `notes/<이름>/` | 개인 작업 메모 |
| [`.agents/skills/`](.agents/skills/) | 팀 공용 AI 스킬 (원본) |
| [`note/양유상/`](note/양유상/) | 기존 자료 (아래 색인) |

## 기존 자료 색인

- [`note/양유상/데모코드/`](note/양유상/데모코드/): API 보안 게이트웨이 킥오프 데모 코드와 평가 증거
- [`note/양유상/데모코드/docs/architecture.md`](note/양유상/데모코드/docs/architecture.md): 킥오프 데모 아키텍처
- [`note/양유상/조사/`](note/양유상/조사/): API 보안 게이트웨이 조사 (2026-09-21)
- [`note/양유상/시연영상/`](note/양유상/시연영상/): 데모 촬영 안내와 근거 문서
- [`note/양유상/데모-해석-상세.md`](note/양유상/데모-해석-상세.md): 데모 해석 문서

## 처음 세팅

1. `git clone https://github.com/AP-EYE/workspace && cd workspace && git switch develop`
2. 이 폴더에서 Claude Code나 Codex를 실행하면 팀 스킬과 `AGENTS.md`가 자동으로 적용된다.
3. `gh auth login`으로 GitHub CLI에 로그인한다. AI가 이슈(할 일)를 읽으려면 필요하다.
4. 작업 전에는 항상 `git pull` 후 `gh issue list --assignee @me`로 내 할 일을 확인한다. 할 일은 [Issues](https://github.com/AP-EYE/workspace/issues)에서 관리한다.

## 외부 링크

- WBS: https://docs.google.com/spreadsheets/d/1BEng0hf4ecWgnHRY2qnwIZOsEwE1eXWsl9n3laP2AFA/edit?usp=sharing

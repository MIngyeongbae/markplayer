# MarkPlayer

광고 없는 Windows 용 동영상 플레이어. 화면에는 영상만 남긴다.

- 검은 화면. 재생 중에는 조작 막대와 커서가 사라진다.
- 조작 막대에 배속 버튼. 탐색 막대에 마우스를 올리면 그 자리의 화면이 미리 보인다.
- 창은 하나. 다른 파일을 열면 떠 있는 창의 영상이 바뀐다.
- 재생은 [mpv](https://mpv.io) 엔진. 4K, 하드웨어 디코딩, 내장 자막과 SMI.
- 인터넷 주소도 연다. 영상이 있는 페이지의 주소를 넣으면 재생하고, 필요하면 파일로 내려받는다.
- 새 기능은 플러그인으로 붙인다. 기본 플러그인은 "AI 로 묻기" 와 "내려받기".

## 설치

Windows 와 Python 3.13 이 필요하다.

```powershell
git clone https://github.com/MIngyeongbae/markplayer
cd markplayer
python -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt
.venv\Scripts\python.exe -I tools\fetch_mpv.py      # mpv 엔진 (7-Zip 이나 반디집 필요)
.venv\Scripts\python.exe tools\build_launcher.py    # MarkPlayer.exe 만들기
.venv\Scripts\python.exe tools\file_assoc.py        # 선택: 영상 우클릭 "연결 프로그램" 에 올리기
.venv\Scripts\python.exe -m pip install playwright  # 선택: 스크립트로 주소를 만드는 페이지에서도 영상 찾기 (Chrome 이나 Edge 를 쓴다)
.venv\Scripts\python.exe -m pip install yt-dlp      # 선택: 유튜브처럼 영상 주소를 감추는 사이트
```

인터넷 영상을 내려받으려면 [ffmpeg](https://ffmpeg.org) 가 PATH 에 있어야 한다.

## 쓰기

`MarkPlayer.exe` 를 실행하고 영상을 창에 끌어다 놓는다. 메뉴는 화면 우클릭.

| 키 | 동작 |
|---|---|
| Space | 재생 / 일시정지 |
| ← / → | 5초 이동 (Ctrl 과 함께 1분) |
| ↑ / ↓ | 볼륨 |
| X / C / Z | 느리게 / 빠르게 / 원래 속도 |
| Enter | 전체 화면 |
| PgUp / PgDn | 이전 / 다음 파일 |
| Ctrl+U / Ctrl+V | 주소 열기 / 복사해 둔 주소 열기 |
| Ctrl+D | 보고 있는 인터넷 영상 내려받기 |
| A | AI 패널 |

## 인터넷 영상

`Ctrl+U` 로 주소를 넣거나, 주소를 복사하고 `Ctrl+V`, 또는 브라우저의 주소를 창에 끌어다 놓는다.

- 영상 파일(mp4, m3u8)의 주소는 바로 재생한다. 페이지의 주소면 플레이어가 그 안의 영상 주소를 직접 찾는다:
  페이지를 읽어 보고, 없으면 Chrome 이나 Edge 를 화면 없이 띄워 브라우저가 받아 가는 영상을 잡는다.
- 로그인이 필요하면 파일 메뉴의 "브라우저 창에서 영상 찾기".
- 유튜브처럼 영상 주소를 감추는 사이트는 이 방법으로 열리지 않는다. [yt-dlp](https://github.com/yt-dlp/yt-dlp) 를 설치해 두면
  그런 페이지에서만 yt-dlp 를 써 본다. 없어도 나머지는 그대로 되고, 파일 메뉴에서 끌 수 있다.
- 보는 중에 `Ctrl+D` 나 조작 막대의 내려받기 버튼을 누르면 `동영상\MarkPlayer` 폴더에 받는다. 받는 동안에도 계속 볼 수 있다.

DRM 이 걸린 영상(넷플릭스 등)은 열 수 없다. 받은 영상은 사이트의 약관과 저작권이 허락하는 범위에서 쓴다.

## AI 로 묻기

영상을 멈추고 궁금한 부분을 드래그한 뒤 질문한다.

API 키를 쓰지 않는다. PC 에 설치된 `claude` 나 `codex` 를 실행하므로 본인의 Claude / ChatGPT 구독으로 쓴다.
로그인은 `claude auth login` 또는 `codex login`.

배포할 때 주의: Anthropic 은 제3자 제품이 사용자의 구독 로그인으로 요청을 보내는 것을 허용하지 않는다
([법적 고지](https://code.claude.com/docs/en/legal-and-compliance)). `markplayer/builtin/ai` 폴더를 빼면 AI 없이 배포할 수 있다.

## 플러그인

`%LOCALAPPDATA%\MarkPlayer\plugins` 에 폴더째 넣고, 우클릭 → 보기 → 확장 기능 관리에서 켠다.
플레이어와 같은 권한으로 실행되므로 믿을 수 있는 것만 켠다.

만드는 법은 [docs/PLUGINS.md](docs/PLUGINS.md), 예제는 `examples/plugins/screenshot`.

## 더 보기

[docs/MANUAL.md](docs/MANUAL.md): 모든 단축키, 재생 설정, 자막, 시험 방법, 측정 결과, 알려진 제한.

## 라이선스

[MIT](LICENSE). 따로 받는 mpv 엔진과 PySide6 등은 각자의 라이선스를 따른다.

마음에 들었고 언젠가 만나게 된다면, 맥주 한 잔 사 주셔도 좋다. (조건이 아니라 부탁이다.)

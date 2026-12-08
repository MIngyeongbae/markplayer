# 확장 기능 만들기

MarkPlayer 에 새 기능은 확장 기능(플러그인)으로 넣는다. 플레이어 본체는 재생과 창만 맡고,
AI 로 묻기도 확장 기능 하나다 (`markplayer/builtin/ai`). 같은 창구(API)를 쓰므로 그 코드가 가장 큰 예제다.
작은 예제는 `examples/plugins/screenshot` (지금 화면을 그림으로 저장).

## 폴더 하나가 확장 기능 하나

```
%LOCALAPPDATA%\MarkPlayer\plugins\
  screenshot\
    plugin.json      소개
    __init__.py      코드 (class Plugin)
    그 밖의 파일      같은 폴더의 다른 .py 는 from . import 이름 으로 쓴다
```

`plugin.json`:

```json
{
  "id": "screenshot",
  "name": "화면 저장",
  "version": "1.0",
  "api": 1,
  "description": "지금 화면을 그림 파일(PNG)로 저장합니다.",
  "author": "만든 사람"
}
```

| 항목 | 뜻 |
|---|---|
| `id` | 필수. 영어 소문자, 숫자, `-`, `_` 로 2~40자. 설정과 데이터 폴더의 이름이 되므로 한번 정하면 바꾸지 않는다 |
| `api` | 필수. 이 확장 기능이 맞춰 만든 창구 버전. 지금은 `1` |
| `name`, `version`, `description`, `author` | 확장 기능 관리 화면에 보이는 글 |

`__init__.py`:

```python
from markplayer.plugin_api import Plugin as Base


class Plugin(Base):
    def activate(self, api):
        self.api = api
        api.add_action("지금 위치 보여 주기", self.show, shortcut="Ctrl+I", menu="내 기능")

    def show(self):
        self.api.show_text(f"{self.api.position:.1f}초 / {self.api.duration:.1f}초")
```

- `activate(api)`: 켤 때 한 번 불린다. 여기서 메뉴, 버튼, 패널, 이벤트를 등록한다.
- `deactivate()`: 끄거나 플레이어를 닫을 때 불린다. 등록한 것은 플레이어가 치우므로, 직접 연 것(파일, 프로세스, 스레드)만 닫는다.

## 사용자에게는 이렇게 보인다

- 폴더를 `plugins` 에 넣기만 해서는 실행되지 않는다. 우클릭 → 보기 → **확장 기능 관리** 에서 사용자가 직접 켜야 한다.
  확장 기능은 플레이어와 같은 권한으로 도는 코드(파일을 읽고 지우고, 인터넷에 보낼 수 있다)이기 때문이다.
- 켜고 끄는 것은 바로 적용된다 (플레이어를 다시 시작하지 않아도 된다).
- 사용자마다 따로다. 한 PC 를 여러 사람이 써도 각자의 `%LOCALAPPDATA%` 에 있는 것만 읽는다.
- 문제가 있는 확장 기능은 목록에 ⚠ 와 이유가 함께 나온다 (소개 파일이 잘못됨, 더 새 플레이어가 필요함, 켜다가 오류 등).

## 창구 (`api`)

`markplayer/plugin_api.py` 에 있는 것이 전부다. 이 파일에 없는 플레이어 안쪽(`api.window` 의 속성 등)은
버전마다 바뀔 수 있으니 쓰지 않는다.

### 정보

| 이름 | 뜻 |
|---|---|
| `api.id`, `api.name` | 이 확장 기능의 id, 이름 |
| `api.app_version` | 플레이어 버전 (`"0.2.0"`) |
| `api.settings` | 이 확장 기능의 설정 (아래) |
| `api.data_dir` | 이 확장 기능만 쓰는 폴더 (`%LOCALAPPDATA%\MarkPlayer\plugin_data\<id>`) |
| `api.app_data_dir` | 플레이어의 데이터 폴더 |
| `api.log(글)` | `plugins.log` 에 한 줄 적기 |
| `api.window` | 메인 창. 대화상자의 부모로만 쓴다 |

### 재생

| 이름 | 뜻 |
|---|---|
| `api.path` | 지금 열린 파일 (`Path`). 인터넷 주소를 보고 있거나 연 것이 없으면 `None` |
| `api.url` | 지금 열린 인터넷 주소 (사용자가 연 주소 그대로). 파일을 보고 있으면 `None` |
| `api.title` | 지금 보는 것의 제목. 파일이면 파일 이름, 인터넷 영상이면 그 영상의 제목 |
| `api.via` | 그 주소를 연 방법: `"direct"` (주소가 영상 파일), `"page"` / `"browser"` (플레이어가 페이지에서 찾음), `"yt-dlp"`. 파일을 보고 있거나 아직 열리지 않았으면 `None` |
| `api.stream` | 플레이어가 페이지에서 직접 찾아낸 영상 `{"url", "headers", "title", "kind", "via"}`. `api.via` 가 `"page"`, `"browser"` 일 때만 있고, 그 밖에는 `None` (그때는 `api.url` 을 그대로 쓰면 된다) |
| `api.position`, `api.duration` | 지금 위치, 전체 길이 (초) |
| `api.paused`, `api.has_video` | 멈춤 여부, 영상이 떠 있는지 |
| `api.open(경로)` | 파일이나 인터넷 주소(http, https) 열기 (자막 파일이면 지금 영상에 붙인다) |
| `api.play()`, `api.pause()`, `api.toggle_pause()` | 재생, 멈춤 |
| `api.seek(초, relative=True, exact=True)` | 지금 자리에서 이동. `relative=False` 면 처음부터 잰 자리로 |
| `api.show_text(글, ms=1500)` | 화면 위에 글을 잠깐 띄우기 |
| `api.tracks("video" \| "audio" \| "sub")` | 트랙 목록 |
| `api.subtitle_text()` | 지금 화면에 나온 자막 글 |
| `api.current_frame()` | 지금 화면 (`PIL.Image`, 원본 크기, 자막 없음). 영상이 없으면 `None` |
| `api.capture(use_mark=True)` | 지금 화면과 표시한 부분을 파일로 저장하고 정보를 돌려준다 |
| `api.get_property(이름)`, `api.set_property(이름, 값)`, `api.command(...)` | 재생 엔진(mpv)을 직접 다루기. [mpv 설명서](https://mpv.io/manual/stable/)의 이름 그대로 |

### 표시

멈춘 화면에서 드래그하면 생기는 사각형. `"mark-made"` 를 받는 확장 기능이 하나라도 켜져 있을 때만 드래그가 표시를 만든다.

| 이름 | 뜻 |
|---|---|
| `api.mark` | 지금 표시 `(x1, y1, x2, y2)`, 영상 기준 0~1 비율. 없으면 `None` |
| `api.clear_mark()` | 표시 지우기 |

### 이벤트

`api.on(이름, 함수)` 로 받는다.

| 이름 | 함수가 받는 것 | 언제 |
|---|---|---|
| `"file-loaded"` | `path` | 영상 파일을 불러왔다 |
| `"url-loaded"` | `url` | 인터넷 주소의 영상을 불러왔다 (여러 개가 든 주소면 영상이 바뀔 때마다) |
| `"position"` | `seconds` | 재생 위치가 바뀌었다 (1초에 10번쯤) |
| `"duration"` | `seconds` | 영상 길이를 알게 됐다 |
| `"pause"` | `paused` | 멈추거나 다시 재생했다 |
| `"end"` | 없음 | 끝까지 재생됐다 |
| `"mark-made"` | `rect` | 드래그로 표시를 만들었다 |
| `"mark-cleared"` | 없음 | 표시가 지워졌다 |
| `"fullscreen"` | `on` | 전체 화면에 들어가거나 나왔다 |

시간으로 부르기: `api.later(ms, 함수)` 는 한 번, `stop = api.every(ms, 함수)` 는 되풀이 (`stop()` 으로 멈춘다).

### 화면

| 이름 | 뜻 |
|---|---|
| `api.add_action(글, 함수, shortcut=None, menu="확장", checkable=False)` | 메뉴 항목. `menu` 이름의 메뉴가 없으면 새로 생긴다. `QAction` 을 돌려준다 |
| `api.add_panel(제목, 위젯, area="right", width=360)` | 창 옆에 붙는 패널 (처음에는 닫혀 있다). `show()`, `hide()`, `toggle()`, `visible`, `width`, `on_visibility(함수)` |
| `api.add_control_button(글, 설명, 함수, checkable=False)` | 아래 조작 막대의 버튼. `QToolButton` 을 돌려준다 |

화면은 PySide6(Qt) 위젯으로 만든다. 색은 플레이어의 검은 바탕을 그대로 물려받으니 따로 칠하지 않는 편이 낫다.
**영상을 가리거나 재생 중에 눈에 띄는 것은 넣지 않는다**: 패널은 닫힌 채로 시작하고, 조작 막대의 버튼은
마우스를 움직이지 않으면 막대와 함께 사라진다.

## 설정 저장

```python
api.settings.set_defaults({"folder": "", "count": 0})   # 아직 없는 값만 채운다
api.settings["count"] += 1
```

플레이어의 `settings.json` 안에 확장 기능별로 따로 저장된다. JSON 으로 저장되므로 숫자, 글, 목록, 사전만 넣는다.
큰 데이터나 파일은 `api.data_dir` 에 둔다.

## 지켜야 할 것

- **단축키**: 이미 쓰이는 단축키를 주면 단축키 없이 메뉴에만 들어간다 (`plugins.log` 에 적힌다). 플레이어가 쓰는
  키는 [MANUAL.md](MANUAL.md) 의 단축키 표에 있다.
- **스레드**: `api` 는 화면 스레드에서만 부른다. 오래 걸리는 일(네트워크, 큰 파일)은 스레드에서 하고 결과만
  `api.run_on_main(함수)` 로 넘긴다. 화면 스레드를 막으면 재생 화면도 멈춘다.
- **오류**: 확장 기능의 함수에서 난 오류는 플레이어를 멈추지 않고 `plugins.log` 에 적힌다. 오류가 10번 나면 그 확장 기능은
  자동으로 꺼진다 (사용자가 다시 켤 수 있다). `"position"` 처럼 자주 불리는 함수는 가볍게 만든다.
- **버전**: `api` 숫자가 플레이어보다 크면 켜지지 않고 "더 새로운 플레이어가 필요합니다" 로 나온다. 창구에 이름이
  더해지는 것은 같은 숫자 안에서 일어나고, 있던 이름의 동작이 바뀌면 숫자가 올라간다.
- **쓸 수 있는 패키지**: 플레이어에 든 것 (Python 표준 라이브러리, PySide6, Pillow). 다른 패키지가 필요하면
  확장 기능 폴더에 함께 넣는다. yt-dlp 와 playwright 는 설치되어 있지 않을 수 있으니, 쓰려면 있는지 먼저 확인한다.
- **파일과 인터넷 주소**: `api.path` 가 `None` 일 수 있다 (인터넷 영상을 볼 때). 파일 이름이 필요하면 `api.title` 을 쓴다.
  둘 다 받으려면 `"file-loaded"` 와 `"url-loaded"` 를 함께 듣는다.
- **남의 것을 건드리지 않기**: 다른 확장 기능의 설정이나 폴더, 사용자의 영상 파일을 고치지 않는다.

## 시험하기

1. 폴더를 `%LOCALAPPDATA%\MarkPlayer\plugins` 에 넣는다.
2. 플레이어에서 우클릭 → 보기 → 확장 기능 관리 → 켠다. 코드를 고쳤으면 껐다 켜면 다시 읽는다.
3. 안 되면 같은 화면의 설명과 `%LOCALAPPDATA%\MarkPlayer\plugins.log` 를 본다.

평소 쓰는 설정을 건드리지 않고 시험하려면 데이터 폴더를 따로 준다:

```powershell
$env:MARKPLAYER_DATA = "C:\temp\mp-test"; .\MarkPlayer.exe --new-window
```

## 플레이어에 기본으로 넣기

`markplayer/builtin/<이름>/` 에 같은 모양(`plugin.json`, `__init__.py`)으로 두면 기본 확장 기능이 된다.
기본 확장 기능은 처음부터 켜져 있고 사용자가 끌 수 있다. 창구는 똑같이 `plugin_api` 만 쓴다.
`builtin/download` (내려받기) 가 짧은 본보기다: 메뉴와 조작 막대 버튼, `api.url` / `api.via` / `api.stream`, 따로 띄운 프로그램의 진행 상황 보이기.

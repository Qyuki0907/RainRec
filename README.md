# RainRec

RainRec 是独立运行的 Windows 录屏和即时回放工具，由 Qyuki_QAQ 维护。此版本通过 GitHub 提供源码和 EXE。

## 使用

1. 打开 RainRec.exe，点击「选择录制来源」。
2. 在「程序」选择一个窗口，或在「屏幕」选择整块显示器。可以点击缩略图后确认，也可以双击。
3. 按需要选择分辨率、30 / 60 / 120 FPS 和视频比特率，然后开始录制。再次点击按钮结束，并保存为 MP4。
4. 也可以开启「即时回放」，有需要时点「保存回放」。默认缓存 30 秒，分段保存可能多带最多约 2 秒的画面。关闭即时回放后清理临时片段。

录像默认保存到 EXE 旁的 Recordings，也可在界面更改。当前版本采集视频画面。游戏声音和麦克风尚未接入。120 FPS 是输出设置，新的画面数量取决于来源、显示器和编码性能。

## 构建

在 Windows x64 上用 Python 3.11 运行：

    py -3.11 -m venv .venv
    .\.venv\Scripts\python.exe -m pip install -r requirements.txt
    .\.venv\Scripts\python.exe -m PyInstaller --noconfirm RainRec.spec

生成 dist\RainRec.exe。在此环境也可直接运行 app.py。依赖、上游和编码库许可见 [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)。

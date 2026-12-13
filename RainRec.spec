from importlib.metadata import distribution
from pathlib import Path
from PyInstaller.utils.hooks import collect_all, collect_delvewheel_libs_directory

root = Path(SPECPATH)
packages = ("av", "windows-capture", "opencv-python", "numpy", "mss", "pywin32", "PyInstaller")
datas = [(str(root / "THIRD_PARTY_NOTICES.md"), ".")]
for package in packages:
    dist = distribution(package)
    for item in dist.files or ():
        if item.name.upper().startswith(("LICENSE", "LICENCE", "COPYING", "NOTICE", "AUTHORS")):
            path = dist.locate_file(item)
            if path.is_file():
                datas.append((str(path), str(Path("licenses", package, item.parent))))
av_data, av_bins, imports = collect_all("av")
av_data, av_bins = collect_delvewheel_libs_directory("av", datas=av_data, binaries=av_bins)
a = Analysis([str(root / "app.py")], binaries=av_bins, datas=datas + av_data,
             hiddenimports=imports + ["windows_capture.windows_capture"])
# Keep the location used by PyAV's Windows DLL loader and drop duplicates.
av_libraries = {Path(name).name.lower() for name, _, _ in a.binaries
                if Path(name).parent.name.lower() == "av.libs"}
a.binaries = [entry for entry in a.binaries
              if not (Path(entry[0]).parent == Path(".") and entry[0].lower() in av_libraries)
              and not Path(entry[0]).name.lower().startswith("opencv_videoio_ffmpeg")]
pyz = PYZ(a.pure)
exe = EXE(pyz, a.scripts, a.binaries, a.datas, [], name="RainRec", console=False, upx=False)

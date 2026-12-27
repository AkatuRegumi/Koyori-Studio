from __future__ import annotations

from pathlib import Path


def test_native_host_avoids_windows_sdk_namespace_collision() -> None:
    source = Path("native/capture_host_wgc_gpu/main.cpp").read_text(encoding="utf-8")

    assert "using namespace winrt;" not in source
    assert "using namespace Windows::" not in source
    assert "#include <winrt/Windows.Foundation.Collections.h>" in source
    assert "using JsonObject = winrt::Windows::Data::Json::JsonObject;" in source
    assert "using GraphicsCaptureItem = winrt::Windows::Graphics::Capture::GraphicsCaptureItem;" in source
    assert "using IDirect3DDevice =" in source
    assert "winrt::Windows::Graphics::DirectX::Direct3D11::IDirect3DDevice;" in source
    assert "using Direct3DDxgiInterfaceAccess =" in source
    assert "::Windows::Graphics::DirectX::Direct3D11::IDirect3DDxgiInterfaceAccess;" in source
    assert "surface.as<Direct3DDxgiInterfaceAccess>()" in source
    assert "surface.as<IDirect3DDxgiInterfaceAccess>()" not in source
    assert "winrt::com_ptr<::IInspectable> inspectable;" in source
    assert "WinrtInspectable const&" in source
    assert "winrt::event_token m_frame_arrived_token" in source


def test_native_build_scripts_are_ascii_and_preserve_spaced_install_paths() -> None:
    installer = Path("scripts/install_g2_native_build_toolchain_keep_open.bat")
    build = Path("scripts/build_native_wgc_gpu_surface_host_keep_open.bat")

    installer_bytes = installer.read_bytes()
    build_bytes = build.read_bytes()
    assert not installer_bytes.startswith(b"\xef\xbb\xbf")
    assert not build_bytes.startswith(b"\xef\xbb\xbf")
    installer_bytes.decode("ascii")
    build_bytes.decode("ascii")

    installer_text = installer_bytes.decode("ascii")
    build_text = build_bytes.decode("ascii")
    assert "^& $env:VS_EXE @args;" in installer_text
    assert "Start-Process -FilePath $env:VSBOOTSTRAPPER -ArgumentList" not in installer_text
    assert "--installPath',$env:VS_DEFAULT_INSTALL" in installer_text
    assert "Common7\\IDE\\CommonExtensions\\Microsoft\\CMake\\CMake\\bin\\cmake.exe" in build_text
    assert '"!CMAKE_EXE!" --build' in build_text
    assert 'set "TARGET=automation_capture_host_wgc_gpu"' in build_text
    assert 'if exist "!HOST!" del /q "!HOST!"' in build_text
    assert '--target "!TARGET!" --clean-first --parallel' in build_text
    assert "stale object files cannot be reused" in build_text

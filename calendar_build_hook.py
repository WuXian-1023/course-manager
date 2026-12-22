"""Buildozer 仅直接支持 application 属性，接收器需作为子元素传给 p4a。"""
from pathlib import Path


def before_apk_build(toolchain):
    receiver = Path(__file__).with_name("calendar_receiver.xml").read_text(encoding="utf-8")
    toolchain.args.unknown_args.extend(["--extra-manifest-application-xml", receiver])

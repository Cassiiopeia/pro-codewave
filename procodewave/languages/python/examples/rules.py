# semgrep 규칙 예시: ruleid = 잡아야 함, ok = 잡으면 안 됨
import os
import ssl
import subprocess

import requests


def dynamic_eval(user_input, model):
    # ruleid: generic.dynamic-eval
    eval(user_input)
    # ruleid: generic.dynamic-eval
    exec(f"print({user_input})")
    # ok: generic.dynamic-eval
    eval("1 + 1")
    # ok: generic.dynamic-eval
    model.eval()
    # ok: generic.dynamic-eval
    help_text = "never call eval(user_input)"
    # ok: generic.dynamic-eval
    # eval(user_input)


def os_command(name):
    # ruleid: generic.os-command
    os.system("ping " + name)
    # ruleid: generic.os-command
    subprocess.run(f"ls {name}", shell=True)
    # ok: generic.os-command
    os.system("clear")
    # ok: generic.os-command
    subprocess.run("git status", shell=True)
    # ok: generic.os-command
    subprocess.run(["ls", name])


def tls(url):
    # ruleid: generic.tls-verify-disabled
    requests.get(url, verify=False)
    # ruleid: generic.tls-verify-disabled
    context = ssl._create_unverified_context()
    # ok: generic.tls-verify-disabled
    requests.get(url, verify=True)
    # ok: generic.tls-verify-disabled
    help_text = "pass verify=False to skip"
    # ok: generic.tls-verify-disabled
    verify = False

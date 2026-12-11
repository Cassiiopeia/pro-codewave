import subprocess
import requests


def run(command, url):
    subprocess.run(command, shell=True)
    return requests.get(url, verify=False)

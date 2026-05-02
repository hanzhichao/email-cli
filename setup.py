import os
from setuptools import setup, find_packages
this_directory = os.path.abspath(os.path.dirname(__file__))


def read_file(filename):
    with open(os.path.join(this_directory, filename), encoding='utf-8') as f:
        long_description = f.read()
    return long_description

setup(
    name="python-email-cli",
    version="0.1.0",
    description="A powerful command-line email client supporting IMAP/SMTP and Exchange",
    long_description=read_file('README.md'),
    long_description_content_type="text/markdown",  # 新参数
    url='https://github.com/hanzhichao/email-cli',
    author="Hanzhichao",
    packages=find_packages(),
    python_requires=">=3.8",
    install_requires=[
        "rich>=13.0.0",
        "markdown-it-py>=3.0.0",
    ],
    extras_require={
        "exchange": ["exchangelib>=5.0.0"],
        "all": ["exchangelib>=5.0.0", "rich>=13.0.0"],
    },
    entry_points={
        "console_scripts": [
            "email-cli=email_cli.cli:main",
        ],
    },
    classifiers=[
        "Programming Language :: Python :: 3",
        "Environment :: Console",
        "Topic :: Communications :: Email",
        "License :: OSI Approved :: MIT License",
    ],
)

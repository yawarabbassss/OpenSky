"""Who makes OpenSky, in one place for the CLI and the Control Center."""

from . import __version__

NAME = "OpenSky"
TAGLINE = "Your AI. Your Desktop. Your Freedom."
REPO = "https://github.com/yawarabbassss/opensky"
CREDIT = "Developed by Yawar Abbas."
LINKS = (
    ("Website", "https://yawarabbas.co"),
    ("GitHub", "https://github.com/yawarabbassss"),
    ("LinkedIn", "https://linkedin.com/in/yawar-abbass"),
    ("Instagram", "https://instagram.com/yawarabbassss"),
    ("Facebook", "https://facebook.com/yawarabbassss"),
    ("TikTok", "https://tiktok.com/@yawarabbassss"),
)


def payload() -> dict:
    return dict(
        name=NAME,
        version=__version__,
        tagline=TAGLINE,
        credit=CREDIT,
        links=[list(link) for link in LINKS],
        repo=REPO,
    )


def text() -> str:
    links = "\n".join(f"  {name:<10} {url}" for name, url in LINKS)
    return f"{NAME} {__version__}\n{TAGLINE}\n\n{CREDIT}\n{links}\n\nMIT License"

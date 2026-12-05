"""Old module name, kept so bots written for Bot Suite keep working.

New bots should use:  from inferni_sdk import InferniApp
"""
from inferni_sdk import *  # noqa: F401,F403
from inferni_sdk import BotSuite, InferniApp  # noqa: F401

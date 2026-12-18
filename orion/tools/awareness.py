"""Grounded self-knowledge from runtime state and matching verification evidence."""
from .. import awareness
from . import Ctx, tool

@tool('system_status', 'Check your actual capabilities, running model, loaded-versus-saved changes, restart need, service readiness and known limitations. Use for what can you do, are updates live, which model are you running, check your capabilities, or do you need a restart. Read-only; never starts services or changes code.', params={'focus':{'type':'string','enum':['overview','activation','models','limits'],'description':'Optional part of the runtime status to report'}}, label='system status')
def system_status(ctx: Ctx, focus: str = "overview") -> str:
    ctx.check()
    return awareness.describe(awareness.status(), focus)

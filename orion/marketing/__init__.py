"""The marketing engine, inside ORION: planner and writer, visuals, queue, publishers, runner and approval pages.

Moved here from the stand-alone Marketing Agent (a separate folder) on 2026-11-23. Its data, brand profiles and
tokens stay where they were (config.yaml `marketing.path`): the database and media in `<path>/data`, brands in
`<path>/brands`, tokens in `<path>/.env`. The owner's rule is unchanged in substance: nothing is published without
the owner's own approval click, and ORION's language model has no tool that approves or publishes.
"""

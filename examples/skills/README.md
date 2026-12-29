# Skills

`release-notes`: a skill with a supporting file. Use it in one of three ways:

- `Hargent(skill_folders=["examples/skills"])`, or `skill_folders: [examples/skills]` in `hargent.yaml`;
- **Settings → Skills → Upload zip** with a zip of the `release-notes` folder;
- **Settings → Skills → Import from Git**: repository `https://github.com/dyeto/hargent.git`, path
  `examples/skills`.

Then give it to an agent (`skills=[{"name": "release-notes"}]`, or the agent's *Skills* tab) and ask for
release notes, or type `/` in the message box and choose it.

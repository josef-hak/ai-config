# Usage

Agent mode (allow all - no questions)
~~~bash
rm -rf ./ai-config-wc
git clone https://github.com/josef-hak/ai-config.git ./ai-config-wc
cp ./ai-config-wc/claude/CLAUDE.md ~/.claude/CLAUDE.md
cp ./ai-config-wc/claude/settings-agent.json ~/.claude/settings.json
mkdir -p ~/.claude/skills
rsync -a ./ai-config-wc/skills/ ~/.claude/skills/
sudo apt install python3-matrix-nio python3-olm  # for the matrix-hook skill
~~~

Local mode (ask about more dangerous permissions)
~~~bash
cp ./ai-config-wc/claude/settings-local.json ~/.claude/settings.json
~~~

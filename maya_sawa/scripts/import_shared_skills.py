"""Replace the shared skills with the JSON list on stdin. Run inside the pod:
    python publish-mcp-skills.py | ssh oke-node-tunnel "kubectl exec -i deploy/maya-sawa -- python -m maya_sawa.scripts.import_shared_skills"
"""
import json
import sys

from maya_sawa.databases.shared_skills_db import get_shared_skills_db


def main() -> None:
    skills = json.load(sys.stdin)
    if not isinstance(skills, list) or not all(isinstance(s, dict) and s.get('name') and s.get('content') for s in skills):
        raise SystemExit('expected a JSON list of {name, description, content, files}')
    print(f"shared skills: {get_shared_skills_db().replace_all(skills)}")


if __name__ == '__main__':
    main()

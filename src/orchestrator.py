import sys
import subprocess
from pathlib import Path

root_dir = Path(__file__).resolve().parent.parent
ingestion_path = root_dir / "src" / "ingestion.py"
staging_path = root_dir / "src" / "staging.py"

def run_stage(stage_name, script_path):
    try:
        result = subprocess.run([sys.executable, str(script_path)], cwd=root_dir)

    except OSError as error:
        print(f"Failed to start the {stage_name} stage: {error}")
        return 1

    return result.returncode


def main():
    ingestion_return_code = run_stage("ingestion", ingestion_path)

    if ingestion_return_code != 0:
        print(f"Ingestion stage failed with exit code {ingestion_return_code}. Execution aborted.")
        return 1

    staging_return_code = run_stage("staging", staging_path)

    if staging_return_code != 0:
        print(f"Staging stage failed with exit code {staging_return_code}. Execution aborted.")
        return 1

    print("Pipeline completed: ingestion and staggin finished successfully.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

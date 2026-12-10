"""Convertit un modèle Opus-MT de Hugging Face au format CTranslate2.

À lancer UNE fois, sur le VPS ou ton PC, dans un environnement à part :
la conversion a besoin de transformers et torch (lourds), le serveur non.

    python3 -m venv ~/convert && source ~/convert/bin/activate
    pip install ctranslate2 transformers sentencepiece torch \
        --extra-index-url https://download.pytorch.org/whl/cpu
    python scripts/convert_mt_model.py --output /srv/ndzo/models/opus-mt-en-fr

Le dossier obtenu (model.bin, source.spm, target.spm) est monté dans le
conteneur sur /models : voir deploy/docker-compose.yml.
"""

import argparse
import subprocess  # nosec B404 : commande fixe, aucune entrée shell
import sys


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--model", default="Helsinki-NLP/opus-mt-en-fr")
    parser.add_argument("--output", required=True)
    parser.add_argument("--quantization", default="int8")
    args = parser.parse_args()

    command = [
        "ct2-transformers-converter",
        "--model",
        args.model,
        "--output_dir",
        args.output,
        "--quantization",
        args.quantization,
        "--copy_files",
        "source.spm",
        "target.spm",
        "--force",
    ]
    print("Conversion :", " ".join(command))
    result = subprocess.run(command, check=False)  # nosec B603
    sys.exit(result.returncode)


if __name__ == "__main__":
    main()

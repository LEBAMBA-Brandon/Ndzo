"""Prépare le modèle de traduction Opus-MT anglais -> français (CTranslate2).

Le Dockerfile lance ce script tout seul. À la main, il ne sert que pour faire
tourner le serveur sans Docker, dans un environnement à part (la conversion a
besoin de torch et transformers, lourds ; le serveur non) :

    pip install torch --index-url https://download.pytorch.org/whl/cpu
    pip install ctranslate2 transformers sentencepiece
    python scripts/convert_mt_model.py --output models/opus-mt-en-fr

puis indiquer ce dossier dans MT_MODEL_DIR.
"""

import argparse

MODEL = "Helsinki-NLP/opus-mt-en-fr"
# Version figée, publiée par le robot de conversion de Hugging Face. La branche
# main n'a que l'ancien format pickle, que PyTorch refuse de charger car il peut
# exécuter du code ; celle-ci contient les mêmes poids en safetensors.
REVISION = "c96fcd7f38a4c0d1ac9b61e255b47f3f7ff55e5e"
FILES = ["*.json", "*.spm", "model.safetensors"]


def main() -> None:
    from ctranslate2.converters import TransformersConverter
    from huggingface_hub import snapshot_download

    parser = argparse.ArgumentParser()
    parser.add_argument("--output", required=True)
    parser.add_argument("--quantization", default="int8")
    args = parser.parse_args()

    source = snapshot_download(MODEL, revision=REVISION, allow_patterns=FILES)
    converter = TransformersConverter(source, copy_files=["source.spm", "target.spm"])
    converter.convert(args.output, quantization=args.quantization, force=True)
    print("Modèle prêt :", args.output)


if __name__ == "__main__":
    main()

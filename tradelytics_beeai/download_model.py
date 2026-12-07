"""Download a public GGUF model from Hugging Face (one-time network access)."""
import argparse
import os
from pathlib import Path
from huggingface_hub import hf_hub_download

if __name__ == '__main__':
    p=argparse.ArgumentParser()
    p.add_argument('--repo',default='bartowski/Qwen2.5-7B-Instruct-GGUF')
    p.add_argument('--file',default='Qwen2.5-7B-Instruct-Q4_K_M.gguf')
    p.add_argument('--output',default='models/model.gguf')
    args=p.parse_args()
    target=Path(args.output).resolve()
    target.parent.mkdir(parents=True,exist_ok=True)
    # Download to the destination directory; atomic rename on same filesystem.
    path=Path(hf_hub_download(repo_id=args.repo,filename=args.file,local_dir=str(target.parent)))
    if path.resolve()!=target:
        os.replace(path,target)
    print('Model available at:',target)

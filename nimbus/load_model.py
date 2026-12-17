from huggingface_hub import snapshot_download


MODEL_ID = "google/embeddinggemma-2"
REVISION = "f9972ac22e696a105c482202646979e33e4b5a1e"


def load_model(*, local_files_only=True):
    return snapshot_download(
        repo_id=MODEL_ID, revision=REVISION, local_files_only=local_files_only
    )


if __name__ == "__main__":
    path = load_model(local_files_only=False)
    print(f"{MODEL_ID} загружена в {path}")

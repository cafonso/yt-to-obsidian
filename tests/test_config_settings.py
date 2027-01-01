from pathlib import Path
import tomllib

import config


def test_carregar_config_isolado_por_env_e_com_vault(tmp_path: Path):
    vault_a = tmp_path / "VaultA"
    vault_b = tmp_path / "VaultB"

    cfg = config.carregar_config(
        env={
            "OBSIDIAN_VAULT_PATH": str(vault_a),
            "GEMINI_MODEL": "gemini-teste",
            "GROQ_API_KEY": "gsk_123",
            "ZOTERO_DATA_DIR": str(tmp_path / "zotero"),
            "ZOTERO_ATIVADO": "0",
            "PROFUNDIDADE_CITACOES_PADRAO": "4",
            "LIMIAR_VIDEO_LONGO": "invalido",
            "PAUSA_ENTRE_VIDEOS_FIO_SEGUNDOS": "150",
            "PAUSA_ENTRE_BLOCOS_SEGUNDOS": "-5",
        }
    )

    assert cfg.vault_path == vault_a
    assert cfg.modelo_gemini == "gemini-teste"
    assert cfg.groq_ativo is True
    assert cfg.dit_ativo is False
    assert cfg.zotero_ativado is False
    assert cfg.profundidade_citacoes_padrao == 4
    assert cfg.limiar_video_longo_segundos == 45 * 60
    assert cfg.pausa_entre_videos_fio_segundos == 150.0
    assert cfg.pausa_entre_blocos_segundos == 0.0

    cfg_b = cfg.com_vault(vault_b)
    assert cfg_b.vault_path == vault_b
    assert cfg_b.livro_registo == vault_b / "logs" / "yt_obsidian.log"
    aliases, decisoes, revisao = cfg_b.caminhos_canonicalizacao()
    assert aliases == vault_b / ".canonicalizacao" / "aliases.yaml"
    assert decisoes == vault_b / ".canonicalizacao" / "decisoes.jsonl"
    assert revisao == vault_b / ".canonicalizacao" / "revisao.md"
    # Imutável: cfg original não foi alterado
    assert cfg.vault_path == vault_a


def test_pyproject_sem_duplicacao_de_streamlit_em_extra_ui():
    pyproject_path = Path(__file__).resolve().parent.parent / "pyproject.toml"
    dados = tomllib.loads(pyproject_path.read_text(encoding="utf-8"))

    deps = dados["project"]["dependencies"]
    extra_ui = dados["project"]["optional-dependencies"]["ui"]

    assert any(d.startswith("streamlit") for d in deps)
    assert not any(d.startswith("streamlit") for d in extra_ui)

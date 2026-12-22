import re
import os
from pathlib import Path
from typing import Optional, Dict, Any, List
from youtube_transcript_api import YouTubeTranscriptApi
import yt_dlp
import subprocess
import glob
import config


def extrair_id_youtube(url: str) -> Optional[str]:
    """Extrai o ID de 11 caracteres de URLs do YouTube."""
    padrao = r'(?:v=|\/v\/|youtu\.be\/|\/embed\/|\/shorts\/|^)([A-Za-z0-9_-]{11})'
    match = re.search(padrao, url)
    return match.group(1) if match else None

    


def formatar_tempo(segundos: float) -> str:
    """Converte segundos para formato [HH:MM:SS] ou [MM:SS]."""
    horas = int(segundos // 3600)
    minutos = int((segundos % 3600) // 60)
    segs = int(segundos % 60)
    if horas > 0:
        return f"[{horas:02d}:{minutos:02d}:{segs:02d}]"
    return f"[{minutos:02d}:{segs:02d}]"

class YouTubeExtractor:
    def __init__(self, idiomas_preferenciais: Optional[List[str]] = None):
        self.idiomas = idiomas_preferenciais or ['pt', 'pt-PT', 'pt-BR', 'en', 'en-US', 'es']
        
    def extrair_playlist(self, url: str) -> Dict[str, Any]:
        """Extrai metadados e a lista ordenada de itens de uma playlist/coleção via yt-dlp."""
        opcoes = {
            "quiet": True,
            "no_warnings": True,
            "skip_download": True,
            "extract_flat": "in_playlist",
            "noprogress": True,
            "socket_timeout": 15,
            "logger": None,
            "progress_hooks": [],
        }
        if os.path.exists("cookies.txt"):
            opcoes["cookiefile"] = "cookies.txt"

        with yt_dlp.YoutubeDL(opcoes) as ydl:
            info = ydl.extract_info(url, download=False)

        if not isinstance(info, dict):
            info = {}

        entradas_brutas = [e for e in (info.get("entries") or []) if isinstance(e, dict)]
        itens: List[Dict[str, Any]] = []

        for idx, entrada in enumerate(entradas_brutas, start=1):
            vid = entrada.get("id") or extrair_id_youtube(entrada.get("url") or "")
            url_item = entrada.get("webpage_url") or entrada.get("url")
            if not url_item and vid:
                url_item = f"https://www.youtube.com/watch?v={vid}"

            data_raw = entrada.get("upload_date")
            data_fmt = (
                f"{data_raw[:4]}-{data_raw[4:6]}-{data_raw[6:8]}"
                if isinstance(data_raw, str) and len(data_raw) == 8
                else data_raw
            )

            itens.append(
                {
                    "ordem": idx,
                    "video_id": vid,
                    "titulo": entrada.get("title") or f"Vídeo {idx}",
                    "url": url_item,
                    "duracao_segundos": entrada.get("duration"),
                    "data_publicacao": data_fmt,
                }
            )

        canal = info.get("uploader") or info.get("channel") or info.get("playlist_uploader")
        canal_url = info.get("uploader_url") or info.get("channel_url")

        return {
            "colecao_id": info.get("id") or url,
            "titulo": info.get("title") or "Coleção sem título",
            "canal": canal,
            "canal_url": canal_url,
            "url_colecao": info.get("webpage_url") or url,
            "descricao": info.get("description") or "",
            "itens": itens,
        }
    
    
    def validar_url_youtube(self, url: str) -> bool:
       """Valida se uma string é um URL do YouTube estruturalmente válido."""
       if not url or not isinstance(url, str):
          return False
       url = url.strip()
       # Verifica se o ID extraído é válido (exatamente 11 caracteres)
       video_id = extrair_id_youtube(url)
       return video_id is not None and len(video_id) == 11    

    def obter_metadados(self, url: str) -> Dict[str, Any]:
        """Recolhe título, canal, data e descrição via yt-dlp sem fazer download do vídeo."""
        opcoes = {
            'quiet': True,
            'no_warnings': True,
            'skip_download': True,
            'extract_flat': False,
            'noplaylist': True,        # ← temporário: será removido quando o modo playlist for implementado
            'noprogress': True,
            'socket_timeout': 15,
            'logger': None,
            'progress_hooks': [],
        }
        if os.path.exists("cookies.txt"):
            opcoes['cookiefile'] = "cookies.txt"

        with yt_dlp.YoutubeDL(opcoes) as ydl:
            info = ydl.extract_info(url, download=False)

            # Rede de segurança para quando o modo playlist for ativado:
            # se o yt-dlp devolver uma playlist, escolhe o vídeo pedido (ou o primeiro).
            if isinstance(info, dict) and info.get("entries"):
                video_id = extrair_id_youtube(url)
                entradas = [e for e in info["entries"] if isinstance(e, dict)]
                alvo = next((e for e in entradas if video_id and e.get("id") == video_id), None)
                if alvo is None and entradas:
                    alvo = entradas[0]
                if alvo is not None:
                    info = {**info, **alvo}

            if not isinstance(info, dict):
                info = {}

            # Se o vídeo for originalmente em português, o yt-dlp (com hl=en por omissão)
            # pode receber título auto-traduzido para inglês pelo YouTube; reobtém com lang=pt.
            idioma_original = str(info.get("language") or "").strip().lower()
            if idioma_original.startswith("pt"):
                try:
                    opcoes_pt = {
                        **opcoes,
                        "extractor_args": {"youtube": {"lang": ["pt"]}},
                    }
                    with yt_dlp.YoutubeDL(opcoes_pt) as ydl_pt:
                        info_pt = ydl_pt.extract_info(url, download=False)
                    if isinstance(info_pt, dict):
                        if info_pt.get("entries"):
                            video_id_pt = extrair_id_youtube(url)
                            entradas_pt = [e for e in info_pt["entries"] if isinstance(e, dict)]
                            alvo_pt = next((e for e in entradas_pt if video_id_pt and e.get("id") == video_id_pt), None)
                            if alvo_pt is None and entradas_pt:
                                alvo_pt = entradas_pt[0]
                            if alvo_pt is not None:
                                info_pt = {**info_pt, **alvo_pt}
                        if info_pt.get("title"):
                            info["title"] = info_pt["title"]
                except Exception:
                    pass

            data_upload = info.get('upload_date')  # Formato YYYYMMDD
            if data_upload and len(data_upload) == 8:
                data_formatada = f"{data_upload[:4]}-{data_upload[4:6]}-{data_upload[6:]}"
            else:
                data_formatada = "Desconhecida"

            live_status = info.get("live_status")
            is_live = bool(info.get("is_live")) or live_status in ("is_live", "is_upcoming")

            return {
                "id": info.get("id"),
                "titulo": info.get("title", "Vídeo sem título"),
                "canal": info.get("uploader") or info.get("channel", "Desconhecido"),
                "canal_id": info.get("channel_id") or info.get("uploader_id", ""),
                "canal_url": info.get('uploader_url') or info.get('channel_url'),
                "data": data_formatada,
                "duracao_segundos": info.get("duration") or 0,
                "url": info.get("webpage_url", url),
                "descricao": info.get("description", ""),
                "capitulos_originais": info.get("chapters") or [],
                "is_live": is_live,
                "live_status": live_status,
            }
    def transcrever_com_groq(self, caminho_audio: str | Path, idioma: str | None = None) -> str:
        """Transcreve um ficheiro de áudio usando o Whisper do Groq.
    
        Devolve o texto completo da transcrição.
        """
        from utils import registar_chamada_groq
        from groq import Groq
        import config

        if not config.GROQ_ATIVO:
            raise RuntimeError("GROQ_API_KEY não configurada.")

        client = Groq(api_key=config.GROQ_API_KEY)
        caminho = Path(caminho_audio)

        if not caminho.exists():
            raise FileNotFoundError(f"Áudio não encontrado: {caminho}")

        with caminho.open("rb") as f:
            transcricao = client.audio.transcriptions.create(
            file=(caminho.name, f.read()),
            model="whisper-large-v3",          # ou "whisper-large-v3-turbo" se disponível
            response_format="text",            # ou "verbose_json" se quiseres timestamps
            language=idioma,                   # "pt", "en", etc. (opcional)
            temperature=0.0,
        )
        registar_chamada_groq("whisper")
        # response_format="text" devolve diretamente a string
        return transcricao if isinstance(transcricao, str) else transcricao.text   
        
    def fatiar_audio(self, caminho_audio: str, duracao_chunk: int | None = None) -> List[Dict[str, Any]]:
        """
        Divide um ficheiro .m4a longo em segmentos usando ffmpeg (-c copy, sem re-encoding).
        Devolve uma lista de dicionários compatível com o pipeline Map-Reduce.
        """
        if duracao_chunk is None:
            duracao_chunk = config.DURACAO_CHUNK_SEGUNDOS

        base_nome = os.path.splitext(caminho_audio)[0]
        padrao_saida = f"{base_nome}_part_%03d.m4a"

        cmd = [
            "ffmpeg",
            "-y",
            "-i", caminho_audio,
            "-f", "segment",
            "-segment_time", str(duracao_chunk),
            "-c", "copy",
            "-reset_timestamps", "1",
            padrao_saida
        ]

        subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True)

        ficheiros_partes = sorted(glob.glob(f"{base_nome}_part_*.m4a"))
        segmentos = []
        for idx, ficheiro in enumerate(ficheiros_partes):
            inicio_s = idx * duracao_chunk
            fim_s = (idx + 1) * duracao_chunk
            segmentos.append({
                "ts_inicio": formatar_tempo(inicio_s),
                "ts_fim": formatar_tempo(fim_s),
                "titulo_sugerido": None,
                "texto": None,
                "caminho_audio_chunk": ficheiro
            })

        return segmentos
    def obter_transcricao_blocos(self, video_id: str) -> Optional[List[Dict[str, Any]]]:
        """Tenta obter os blocos brutos da transcrição (start, duration, text)."""
        blocos = None
        # Tentativa 1: get_transcript legado ou api.fetch direta
        try:
            if hasattr(YouTubeTranscriptApi, 'get_transcript'):
                blocos = YouTubeTranscriptApi.get_transcript(video_id, languages=self.idiomas)
            else:
                api = YouTubeTranscriptApi()
                fetched = api.fetch(video_id, languages=self.idiomas)
                blocos = fetched.to_raw_data()
        except Exception:
            pass

        # Tentativa 2: listar transcrições disponíveis (incluindo auto-geradas)
        if not blocos:
            try:
                if hasattr(YouTubeTranscriptApi, 'list_transcripts'):
                    transcript_list = YouTubeTranscriptApi.list_transcripts(video_id)
                else:
                    api = YouTubeTranscriptApi()
                    transcript_list = api.list(video_id)

                for idioma in self.idiomas:
                    try:
                        t = transcript_list.find_transcript([idioma])
                        fetched = t.fetch()
                        blocos = fetched.to_raw_data() if hasattr(fetched, 'to_raw_data') else fetched
                        break
                    except Exception:
                        continue

                if not blocos:
                    for t in transcript_list:
                        fetched = t.fetch()
                        blocos = fetched.to_raw_data() if hasattr(fetched, 'to_raw_data') else fetched
                        break
            except Exception:
                pass

        if not blocos:
            return None

        blocos_limpos = []
        for b in blocos:
            texto = b.get('text', '').replace('\n', ' ').strip()
            if texto:
                blocos_limpos.append({
                    'start': float(b.get('start', 0)),
                    'duration': float(b.get('duration', 0)),
                    'text': texto
                })
        return blocos_limpos if blocos_limpos else None

    def obter_transcricao(self, video_id: str) -> Optional[str]:
        """Tenta obter a transcrição de texto formatada com timestamps."""
        blocos = self.obter_transcricao_blocos(video_id)
        if not blocos:
            return None
        linhas = [f"{formatar_tempo(b['start'])} {b['text']}" for b in blocos]
        return "\n".join(linhas)

    def descarregar_audio(self, url: str, video_id: str) -> str:
        """Descarrega apenas o stream de áudio comprimido em formato leve (m4a)."""
        caminho_audio = f"temp_audio_{video_id}.m4a"
        opcoes = {
            'format': 'ba[ext=m4a]/ba',
            'outtmpl': caminho_audio,
            'quiet': True,
            'no_warnings': True,
            'noprogress': True,        # ← NOVO: sem barra de progresso
            'logger': None,            # ← NOVO: sem logger custom
            'progress_hooks': [],      # ← NOVO: sem hooks
            'noplaylist': True,        # ← 20261206: evitar usar playlist
            'socket_timeout': 15,
            
        }
        if os.path.exists("cookies.txt"):
            opcoes['cookiefile'] = "cookies.txt"

        try:
            with yt_dlp.YoutubeDL(opcoes) as ydl:
                ydl.download([url])
        except Exception:
            for sufixo in ("", ".part", ".ytdl"):
                if os.path.exists(caminho_audio + sufixo):
                    try:
                        os.remove(caminho_audio + sufixo)
                    except Exception:
                        pass
            raise

        return caminho_audio

    def extrair_tudo(self, url: str) -> Dict[str, Any]:
        """Combina metadados e transcrição ou ativa o áudio fallback em caso de bloqueio."""
        if not self.validar_url_youtube(url):
            raise ValueError(f"URL do YouTube inválido ou malformado: '{url}'")

        video_id = extrair_id_youtube(url)
        if not video_id:
            raise ValueError(f"URL inválido do YouTube: {url}")

        metadados = self.obter_metadados(url)
        eh_direto = bool(metadados.get("is_live")) or metadados.get("live_status") in ("is_live", "is_upcoming")

        blocos = [] if eh_direto else self.obter_transcricao_blocos(video_id)
        transcricao = "\n".join([f"{formatar_tempo(b['start'])} {b['text']}" for b in blocos]) if blocos else None
        caminho_audio = None

        if not transcricao and not eh_direto:
            print("  ⚠️ Legendas de texto bloqueadas ou indisponíveis no YouTube.")
            print("  🎧 A descarregar áudio leve para análise direta pelo Gemini Flash...")
            caminho_audio = self.descarregar_audio(url, video_id)
            # Tenta transcrever com Groq Whisper antes de enviar o áudio ao Gemini
            try:
                print("  🎙️ A tentar transcrição com Groq Whisper...")
                transcricao = self.transcrever_com_groq(caminho_audio, idioma="pt")
                print("  ✓ Transcrição obtida via Groq Whisper.")
                # Limpa o áudio temporário (já não é necessário)
                try:
                    Path(caminho_audio).unlink(missing_ok=True)
                except Exception:
                    pass
                caminho_audio = None
            except Exception as e:
                print(f"  ⚠️ Groq Whisper falhou ({e}). A enviar áudio ao Gemini...")
                # Mantém o comportamento original: caminho_audio fica definido
                # para ser enviado ao Gemini mais à frente

        duracao = metadados.get("duracao_segundos") or 0
        if duracao == 0 and blocos:
            ultimo = blocos[-1]
            duracao = int(ultimo['start'] + ultimo.get('duration', 0))
        metadados["duracao_segundos"] = duracao

        return {
            **metadados,
            "transcricao": transcricao,
            "transcricao_blocos": blocos,
            "caminho_audio": caminho_audio
        }

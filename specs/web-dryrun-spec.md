# Especificação Fase 3 — Painel Web Interativo, Dry-Run com Thumbnails e Suporte Windows/Debian (`rclone`)

## 1. Objetivo
Permitir executar, calibrar, revisar visualmente e aprovar a triagem de grandes acervos de fotos (incluindo OneDrive montado via `rclone` no Debian ou pastas locais no Windows) **sem precisar decorar comandos ou depender de IA**.

---

## 2. Fluxo Completo (3 Etapas)

### Etapa 1 — Dry-Run (Análise somente leitura)
- Usuário escolhe a pasta raiz (navegando pelas pastas do computador/servidor na própria interface web) e inicia a análise.
- O motor percorre todas as subpastas compatíveis **sem mover nem copiar nenhum arquivo original**.
- Para cada imagem, executa uma única vez:
  1. **Buffalo_L** (detecção facial + área relativa + heurística de print).
  2. **CLIP ViT-B/32** (probabilidades de `Fotos_Outros` vs. `Nao_Foto` e `Documentos` vs. `Prints_Mensagens`, além do sub-rótulo principal como `foto_planta`, `foto_animal`, `cartao_mensagem`, `documento_papel`).
  3. Geração de **thumbnail JPEG leve** (`240px`, ~8–15 KB) em cache local (`.cache_triagem/<sessao_id>/thumbs/`), fora do OneDrive.
- Salva todos os scores brutos em `.cache_triagem/<sessao_id>/sessao.json` (permitindo fechar e reabrir a revisão depois sem reprocessar!).

### Etapa 2 — Revisão Visual Ao Vivo + Sliders + Ajustes Manuais
- Na página web, o usuário visualiza as miniaturas separadas por categoria:
  - `Com_Rosto`
  - `Fotos_Outros`
  - `Documentos`
  - `Prints_Mensagens`
  - `Revisar`
- **Sliders com explicação em português** (e presets `Equilibrado`, `Conservador`, `Agressivo`):
  - **Buffalo_L — Confiança de Rosto (`0.65`)**
  - **Buffalo_L — Corte de Revisão/Zoom (`0.40`)**
  - **CLIP — Confiança Geral (`0.60`)**
  - **CLIP — Corte de Documentos (`0.55`)**
- Ao mexer em qualquer slider, **todas as fotos são reclassificadas instantaneamente em memória (< 10 ms)** usando os scores salvos — sem rodar ML nem ler o OneDrive novamente.
- Cada card exibe miniatura (clicável para ampliar), subpasta/nome, palpite do modelo (`foto_cena_real`, `cartao_mensagem`, etc.) e score.
- O usuário pode **reclassificar manualmente** qualquer foto (ex.: tirar 2 fotos de `Revisar` e jogar para `Fotos_Outros`) — overrides manuais são preservados mesmo se os sliders forem ajustados.

### Etapa 3 — Mapeamento de Pastas de Destino + Aprovar & Executar
- Antes de executar, o usuário define o **nome da pasta de destino** para cada categoria:
  - Pode **agrupar várias categorias na mesma pasta** (ex.: colocar `Aprovadas` em `Com_Rosto`, `Fotos_Outros` e `Documentos`, e `Descartar` em `Prints_Mensagens`).
  - Pode marcar **"Manter na origem (não mover)"** para qualquer categoria específica.
- Opções de organização:
  - **Preservar estrutura de subpastas** (ex.: `Aprovadas/WhatsApp/img.jpg`) **ou** **Juntar tudo direto na pasta de destino** (com resolução automática de nomes duplicados sem sobrescrever).
  - **Ação:** `Mover` (padrão — garante que só sai da origem o que foi analisado; no `rclone mount` usa move remoto via API quando no mesmo mount) ou `Copiar`.
- Gera `registro.csv` com auditoria completa e oferece botão **Desfazer** diretamente na interface web.

---

## 3. Compatibilidade Windows & Debian/Linux (`rclone`)
- **Windows:** `iniciar.cmd` instala `requirements.txt` (`onnxruntime-directml`), inicia `app_web.py` e abre o navegador em `http://127.0.0.1:8765`.
- **Debian / Linux:** `iniciar.sh` instala `requirements-linux.txt` (`onnxruntime`), inicia `app_web.py --host 0.0.0.0 --port 8765` (acessível via LAN/Tailscale).
- **Dica para `rclone mount` (OneDrive no Debian):**
  ```bash
  rclone mount onedrive-mae: /mnt/onedrive-mae \
    --vfs-cache-mode full \
    --vfs-cache-max-size 10G \
    --dir-cache-time 30m \
    --daemon
  ```
  > **Importante:** mantenha a pasta de saída dentro do mesmo mount (`/mnt/onedrive-mae`) para que `Mover` execute move server-side no OneDrive sem re-upload.

import io
from fastapi import FastAPI, File, UploadFile, HTTPException
from PIL import Image, ImageOps
from ultralytics import YOLO
import pytesseract

app = FastAPI(title="Serviço de Visão Computacional")

modelo = YOLO("yolov8n.pt")

CLASSES_PERMITIDAS = [41, 58, 75]


@app.get("/health")
def health_check():
    return {"status": "ok", "servico": "visao"}


@app.post("/analisar")
async def analisar_imagem(arquivo: UploadFile = File(...)):
    try:
        conteudo = await arquivo.read()
        img = ImageOps.exif_transpose(Image.open(io.BytesIO(conteudo))).convert("RGB")
    except Exception as e:
        raise HTTPException(status_code=400, detail=f"Arquivo de imagem inválido: {str(e)}")

    resultado = modelo(img, classes=CLASSES_PERMITIDAS, conf=0.15)[0]
    deteccoes = []

    for caixa in resultado.boxes:
        coordenadas = tuple(map(int, caixa.xyxy[0].tolist()))
        recorte = img.crop(coordenadas)
        texto_extraido = pytesseract.image_to_string(recorte, lang="por").strip()

        deteccoes.append({
            "classe": resultado.names[int(caixa.cls)],
            "confianca": round(float(caixa.conf), 4),
            "texto_lido": texto_extraido if texto_extraido else None
        })

    return {"deteccoes": deteccoes}

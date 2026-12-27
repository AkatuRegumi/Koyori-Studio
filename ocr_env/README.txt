Koyori optional local Tesseract language data directory.

Pretrained *.traineddata files are intentionally excluded from the public source
repository. Koyori supports rapidocr (Apache-2.0) by default; if you prefer
Tesseract OCR, install Tesseract separately, place Apache-2.0 tessdata files
(e.g. eng.traineddata, chi_sim.traineddata) here, and set
AUTOMATION_STUDIO_TESSERACT_CMD if needed.

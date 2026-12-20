"""Write a sequence of production documents as a single atomic PDF."""
from PySide6.QtCore import QIODevice, QRectF, QSaveFile
from PySide6.QtGui import QPainter, QPdfWriter


def save_pdf(path, documents, progress=lambda done, total: True):
    documents = tuple(documents)
    total = sum(len(doc.pages) for doc in documents)
    if not total:
        raise ValueError("Нет листов для экспорта.")
    if not progress(0, total):
        return False
    output = QSaveFile(str(path))
    if not output.open(QIODevice.WriteOnly):
        raise OSError(output.errorString())
    try:
        if not _write(output, documents, total, progress):
            return False
        if not output.commit():
            raise OSError(output.errorString())
        return True
    finally:
        if output.isOpen():
            output.cancelWriting()


def _write(output, documents, total, progress):
    writer = QPdfWriter(output)
    writer.setCreator("PalletizationLab")
    writer.setTitle(documents[0].title)
    writer.setResolution(300)
    painter = QPainter()
    number = 0
    try:
        for doc in documents:
            if not writer.setPageLayout(doc.page_layout()):
                raise ValueError("Не удалось задать размер страницы PDF.")
            for index in range(len(doc.pages)):
                if not (writer.newPage() if number else painter.begin(writer)):
                    raise OSError("Не удалось создать страницу PDF.")
                number += 1
                doc.paint(painter, index, QRectF(0, 0, writer.width(), writer.height()),
                          numbering=(number, total))
                if not progress(number, total):
                    return False
        if not painter.end():
            raise OSError("Не удалось завершить запись PDF.")
        return True
    finally:
        if painter.isActive():
            painter.end()

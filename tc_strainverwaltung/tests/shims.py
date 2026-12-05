"""Ersatzmodule nur für Testläufe ohne installierte Pakete (z. B. ohne Internet).
Im Add-on-Container mit echten Paketen werden sie nicht verwendet."""
import sys
import types


def install():
    try:
        import fastapi  # noqa
        import pydantic  # noqa
    except ImportError:
        fa = types.ModuleType("fastapi")

        class HTTPException(Exception):
            def __init__(self, status_code, detail=None):
                self.status_code, self.detail = status_code, detail

        class FastAPI:
            def get(self, *a, **k):
                return lambda f: f

            def post(self, *a, **k):
                return lambda f: f

        fa.HTTPException, fa.FastAPI = HTTPException, FastAPI
        fr = types.ModuleType("fastapi.responses")

        class FileResponse:
            def __init__(self, *a, **k):
                pass

        class Response:
            def __init__(self, content, media_type=None, headers=None):
                self.body, self.media_type, self.headers = content, media_type, headers or {}

        fr.FileResponse, fr.Response = FileResponse, Response
        sys.modules["fastapi"], sys.modules["fastapi.responses"] = fa, fr

        pd = types.ModuleType("pydantic")

        def Field(default=None, **k):
            return default

        class BaseModel:
            def __init__(self, **k):
                for n in getattr(type(self), "__annotations__", {}):
                    setattr(self, n, k.get(n, getattr(type(self), n, None)))

            def model_dump(self):
                return {n: getattr(self, n) for n in type(self).__annotations__}

        pd.Field, pd.BaseModel = Field, BaseModel
        sys.modules["pydantic"] = pd
    try:
        import qrcode  # noqa
    except ImportError:
        import cv2
        qc = types.ModuleType("qrcode")

        class constants:
            ERROR_CORRECT_L = 0
            ERROR_CORRECT_M = 1

        class QRCode:
            def __init__(self, error_correction=1, **k):
                self.ec, self.d = error_correction, ""

            def add_data(self, d):
                self.d = d

            def make(self, fit=True):
                pass

            def get_matrix(self):
                p = cv2.QRCodeEncoder_Params()
                p.correction_level = self.ec
                im = cv2.QRCodeEncoder.create(p).encode(self.d)
                im = im[2:-2, 2:-2]
                return [[bool(v == 0) for v in row] for row in im]

        qc.constants, qc.QRCode = constants, QRCode
        sys.modules["qrcode"] = qc

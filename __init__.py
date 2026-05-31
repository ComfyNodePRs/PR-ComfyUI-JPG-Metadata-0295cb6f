from .nodes import SaveImageJPG, PreviewImageJPG

NODE_CLASS_MAPPINGS = {
    "SaveImageJPG": SaveImageJPG,
    "PreviewImageJPG": PreviewImageJPG,
}

NODE_DISPLAY_NAME_MAPPINGS = {
    "SaveImageJPG": "Save Image (JPG)",
    "PreviewImageJPG": "Preview Image (JPG)",
}

__all__ = ["NODE_CLASS_MAPPINGS", "NODE_DISPLAY_NAME_MAPPINGS"]

WEB_DIRECTORY = "./web"
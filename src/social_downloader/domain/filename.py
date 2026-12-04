def split_extension(filename: str) -> tuple[str, str]:
    name, dot, ext = filename.rpartition(".")
    if dot == "":
        return (filename, "")
    return (name, ext)


def gif_filename(filename: str) -> str:
    name, _ = split_extension(filename)
    return f"{name}.gif"


def mute_filename(filename: str) -> str:
    name, ext = split_extension(filename)
    if ext == "":
        return f"{name}_mute"
    return f"{name}_mute.{ext}"

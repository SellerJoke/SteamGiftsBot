from pathlib import Path

_PYPROJECT_TOML: str = 'pyproject.toml'
# 定位项目根目录
_directory: Path = Path(__file__).resolve().parent
while not (_directory / _PYPROJECT_TOML).is_file():
    parent_dir = _directory.parent
    if parent_dir == _directory:
        raise FileNotFoundError(f"找不到{_PYPROJECT_TOML}文件，无法定位项目根目录")
    _directory = parent_dir
ROOT_DIR: Path = _directory

if __name__ == "__main__":
    print(ROOT_DIR)

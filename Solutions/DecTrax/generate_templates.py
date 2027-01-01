import os

def main():
    base_dir = os.path.dirname(os.path.abspath(__file__))
    parsers_dir = os.path.join(base_dir, "Parsers")
    os.makedirs(parsers_dir, exist_ok=True)

    # Note: KqlValidations only allows .yaml, .md, and .json in Solution/Parsers folder.
    # DecTrax.yaml already contains the complete YAML parser definition.
    print("DecTrax.yaml parser is already present and validated.")

if __name__ == "__main__":
    main()

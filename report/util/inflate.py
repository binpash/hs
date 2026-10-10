import sys
import os
import shutil

def convert_to_bytes(size_str):
    """Convert a size string (like '5M') to bytes."""
    size_unit = size_str[-1].upper()
    size_value = int(size_str[:-1])

    if size_unit == 'K':
        return size_value * 1024
    elif size_unit == 'M':
        return size_value * 1024 * 1024
    elif size_unit == 'G':
        return size_value * 1024 * 1024 * 1024
    else:
        return int(size_str)  # If no unit, assume it's in bytes

def inflate_file(input_file, target_size_str):
    """Inflate the input file to the target size in memory and write it to disk.
    Returns the output file's name, marked when the input was only copied."""
    target_size_bytes = convert_to_bytes(target_size_str)

    # Read the content of the input file
    with open(input_file, 'rb') as f:
        content = f.read()
    input_size = len(content)

    # If the target size is not larger than the input, copy the file instead
    output_file = f"{target_size_str}-{os.path.basename(input_file)}"
    if target_size_bytes <= input_size:
        shutil.copy(input_file, output_file)
        return f"{output_file} (copied: input is already >= {target_size_str})"

    # Duplicate content in memory to reach the target size
    while len(content) * 2 <= target_size_bytes:
        content += content  # Exponentially double the content

    # Final adjustment to reach the exact target size
    remaining_bytes = target_size_bytes - len(content)
    if remaining_bytes > 0:
        content += content[:remaining_bytes]

    # Write the inflated content to a new file
    with open(output_file, 'wb') as f:
        f.write(content)
    return output_file

if __name__ == "__main__":
    # Check if enough arguments are provided
    if len(sys.argv) < 3:
        print("Usage: python inflate_file.py <input_file> <target_size_1> [<target_size_2> ...]")
        sys.exit(1)

    input_file = sys.argv[1]
    target_sizes = sys.argv[2:]

    if not os.path.isfile(input_file):
        print(f"Error: Input file '{input_file}' not found.", file=sys.stderr)
        sys.exit(1)

    # One line per input: every size it was inflated to, by output name
    outputs = [inflate_file(input_file, size) for size in target_sizes]
    print(f"{input_file} -> {', '.join(outputs)}")

import sys
import os

def inflate_file(input_file, content, times, inplace=False):
    """Inflate the input file by duplicating its content a specified number of times.
    Returns the output file's name."""
    # Determine output file name
    if inplace:
        output_file = input_file
    else:
        output_file = f"{times}x-{os.path.basename(input_file)}"

    # Write the inflated content to the file
    with open(output_file, 'wb') as f:
        f.write(content * times)
    return output_file

if __name__ == "__main__":
    args = [a for a in sys.argv[1:] if a != '-i']
    inplace = '-i' in sys.argv
    # Check if enough arguments are provided; in-place takes a single count
    if len(args) < 2 or (inplace and len(args) != 2):
        print("Usage: python inflate_x.py <input_file> <times> [<times> ...]\n"
              "       python inflate_x.py <input_file> <times> -i")
        sys.exit(1)

    input_file = args[0]

    # Validate the times parameters
    try:
        counts = [int(t) for t in args[1:]]
        if any(t <= 0 for t in counts):
            raise ValueError
    except ValueError:
        print(f"Error: times must be positive integers, not {' '.join(args[1:])}", file=sys.stderr)
        sys.exit(1)

    # Check if input file exists
    if not os.path.isfile(input_file):
        print(f"Error: Input file '{input_file}' not found.", file=sys.stderr)
        sys.exit(1)

    # Read the content of the input file once; every count starts from it
    with open(input_file, 'rb') as f:
        content = f.read()
    if len(content) == 0:
        print(f"Error: Input file '{input_file}' is empty.", file=sys.stderr)
        sys.exit(1)

    # One line per input: every count it was inflated by, by output name
    if inplace:
        inflate_file(input_file, content, counts[0], inplace=True)
        print(f"{input_file} -> inflated {counts[0]}x in place")
    else:
        outputs = [inflate_file(input_file, content, t) for t in counts]
        print(f"{input_file} -> {', '.join(outputs)}")

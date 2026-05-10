import argparse

def greet(args):
    """인사말을 출력합니다."""
    print(f"안녕하세요, {args.name}님!")

def calculate_add(args):
    """두 숫자를 더합니다."""
    result = args.num1 + args.num2
    print(f"덧셈 결과: {args.num1} + {args.num2} = {result}")

def calculate_subtract(args):
    """두 숫자를 뺍니다."""
    result = args.num1 - args.num2
    print(f"뺄셈 결과: {args.num1} - {args.num2} = {result}")

def main():
    parser = argparse.ArgumentParser(description="간단한 자동화 CLI 도구")
    subparsers = parser.add_subparsers(dest="command", help="사용 가능한 명령어")

    # 'greet' 명령어 설정
    greet_parser = subparsers.add_parser("greet", help="인사말을 출력합니다.")
    greet_parser.add_argument("--name", type=str, default="World", help="인사할 대상의 이름")
    greet_parser.set_defaults(func=greet)

    # 'calculate' 명령어 설정
    calculate_parser = subparsers.add_parser("calculate", help="간단한 계산을 수행합니다.")
    calculate_subparsers = calculate_parser.add_subparsers(dest="calc_command", help="계산 명령어")

    # 'calculate add' 명령어 설정
    add_parser = calculate_subparsers.add_parser("add", help="두 숫자를 더합니다.")
    add_parser.add_argument("num1", type=int, help="첫 번째 숫자")
    add_parser.add_argument("num2", type=int, help="두 번째 숫자")
    add_parser.set_defaults(func=calculate_add)

    # 'calculate subtract' 명령어 설정
    subtract_parser = calculate_subparsers.add_parser("subtract", help="두 숫자를 뺍니다.")
    subtract_parser.add_argument("num1", type=int, help="첫 번째 숫자")
    subtract_parser.add_argument("num2", type=int, help="두 번째 숫자")
    subtract_parser.set_defaults(func=calculate_subtract)

    args = parser.parse_args()

    if hasattr(args, "func"):
        args.func(args)
    else:
        parser.print_help()

if __name__ == "__main__":
    main()

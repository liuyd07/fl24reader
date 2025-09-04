import pandas as pd
import os
# import polars as pl
def main():
    # load the csv file names in this folder.
    filenames = [f for f in os.listdir() if f.endswith(".csv")]
    # display the filenames
    print(filenames)

    # in for loop read the csv file separetly and transfer into Parquet file with same name but different suffix.
    for filename in filenames:
        df = pd.read_csv(filename)
        # display filename
        print(filename)
        df.to_parquet(filename.replace(".csv", ".parquet"))
        # display transfer done message
        print("Transfer Done")

if __name__ == "__main__":
    print("start compressing")
    main()


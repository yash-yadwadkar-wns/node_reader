import pandas as pd
import os
import re
from date import timestamp as my_date 

IDLE_ALERT_THRESHOLD = 40  # files with CPU idle time below this are listed in the terminal output

def parse_date(series, file_type):
    """Parses dates based on the specific file format to stop warnings."""
    if file_type == "summary":
        return pd.to_datetime(series, format='%d %b %Y %H:%M:%S GMT', errors='coerce')
    else:
        return pd.to_datetime(series, errors='coerce')

def process_node_data(root_path, target_date_str):
    if not os.path.exists(root_path):
        print(f"Error: The path '{root_path}' does not exist.")
        return

    try:
        target_dt = pd.to_datetime(target_date_str).date()
    except Exception as e:
        print(f"Error parsing date {target_date_str}: {e}")
        return

    final_summary_data = []
    low_idle_report = []  # (node, file name, lowest idle time) for every file below the threshold

    for dirpath, dirnames, filenames in sorted(os.walk(root_path)):
        node_name = os.path.basename(dirpath)
        if not node_name.lower().startswith("node"):
            continue

        csv_files = [f for f in filenames if f.endswith('.csv')]
        perf_results = []
        node_avg_mean = 0.0
        node_max_mean = 0.0
        
        print(f"\n" + "="*60)
        print(f" DATA FOR: {node_name.upper()} ")
        print("="*60)

        summary_files = [f for f in csv_files if f.lower().startswith("engine_call")]
        if summary_files:
            summary_file_name = summary_files[0]
            try:
                df_s = pd.read_csv(os.path.join(dirpath, summary_file_name), header=None, low_memory=False)
                df_s[0] = parse_date(df_s[0], "summary")
                df_filtered_s = df_s[df_s[0].dt.date == target_dt].copy()

                engine_mask = df_filtered_s[1].astype(str).str.contains(r'execution\d+', case=False, na=False)
                df_final_s = df_filtered_s[engine_mask].copy()

                if not df_final_s.empty:
                    vals = pd.to_numeric(df_final_s[8], errors='coerce').dropna()
                    if not vals.empty:
                        node_max_mean = vals.max()
                        node_avg_mean = vals.mean()
                
                print(f"file - {summary_file_name} -")
                print(f"{' ': <40} max {' ': <35} Avg")
                print(f"mean other time : {' ': <18} {node_max_mean:.2f} {' ': <32} {node_avg_mean:.2f}")
                print("-" * 76)
            except Exception as e:
                print(f"Error reading summary file {summary_file_name}: {e}")

        perf_files = [f for f in csv_files if f.lower().startswith("perf_monitor_db")]
        for file_name in perf_files:
            try:
                df_p = pd.read_csv(os.path.join(dirpath, file_name), header=None, low_memory=False)
                df_p[0] = parse_date(df_p[0], "perf")
                df_filtered_p = df_p[df_p[0].dt.date == target_dt].copy()
                
                if not df_filtered_p.empty:
                    col_d = pd.to_numeric(df_filtered_p[3], errors='coerce').dropna()
                    col_h = pd.to_numeric(df_filtered_p[7], errors='coerce').dropna()
                    if not col_d.empty and not col_h.empty:
                        perf_results.append({
                            "File Name": file_name,
                            "CPU Idle Time (Lowest)": col_d.min(),
                            "JAVA Work Queue (Highest)": col_h.max()
                        })
            except Exception as e:
                print(f"Error processing {file_name}: {e}")

        if perf_results:
            perf_df = pd.DataFrame(perf_results).sort_values(by="File Name")
            print(perf_df.to_string(index=False))

            # --- Files where CPU idle time is below the threshold ---
            low_idle_df = perf_df[perf_df["CPU Idle Time (Lowest)"] < IDLE_ALERT_THRESHOLD]
            print(f"\nFiles with CPU idle time < {IDLE_ALERT_THRESHOLD}% in {node_name}:")
            if low_idle_df.empty:
                print("  None")
            else:
                for _, row in low_idle_df.iterrows():
                    print(f"  {row['File Name']}  (lowest idle: {row['CPU Idle Time (Lowest)']:.2f}%)")
                    low_idle_report.append((node_name, row["File Name"], row["CPU Idle Time (Lowest)"]))
            
            # Column headers now describe the metric only; the thresholds are
            # shown through the LOW / MEDIUM / HIGH colours in the Excel file.
            final_summary_data.append({
                "Node": node_name,
                "Avg Mean Other Time (ms)": round(node_avg_mean, 2),
                "Peak Mean Other Time (ms)": round(node_max_mean, 2),
                "Min Idle Time (%)": round(perf_df["CPU Idle Time (Lowest)"].min(), 2),
                "Max Java Work Queue < 100": int(perf_df["JAVA Work Queue (Highest)"].max())
            })

    # --- 3. FINAL SUMMARY & EXCEL TABLE GENERATION ---
    if final_summary_data:
        print(f"\nFinal summary -")
        keys = list(final_summary_data[0].keys())
        header_text = f"{keys[0]: <15} {keys[1]: <32} {keys[2]: <32} {keys[3]: <25} {keys[4]}"
        print(header_text)
        print("-" * len(header_text))
        
        for item in final_summary_data:
            print(f"{item[keys[0]]: <15} "
                  f"{item[keys[1]]: <32.2f} "
                  f"{item[keys[2]]: <32.2f} "
                  f"{item[keys[3]]: <25.2f} "
                  f"{item[keys[4]]}")

        # --- Consolidated list of low CPU idle files across all nodes ---
        print(f"\nFiles with CPU idle time < {IDLE_ALERT_THRESHOLD}% (all nodes) -")
        if not low_idle_report:
            print("  None")
        else:
            for node, fname, idle in low_idle_report:
                print(f"  {node: <15} {fname: <50} {idle:.2f}%")

        output_folder = "report_generated"
        if not os.path.exists(output_folder):
            os.makedirs(output_folder)

        excel_filename = f"Server_Log_Report_{target_date_str}.xlsx"
        full_path = os.path.join(output_folder, excel_filename)
        summary_df = pd.DataFrame(final_summary_data)

        try:
            # Use XlsxWriter to create the table and formatting
            writer = pd.ExcelWriter(full_path, engine='xlsxwriter')
            summary_df.to_excel(writer, index=False, sheet_name='Summary')
            
            workbook  = writer.book
            worksheet = writer.sheets['Summary']
            (max_row, max_col) = summary_df.shape

            # Create Table
            column_settings = [{'header': column} for column in summary_df.columns]
            worksheet.add_table(0, 0, max_row, max_col - 1, {
                'columns': column_settings,
                #'style': 'Table Style Medium 1' #this is black (15,)
                #'style': 'Table Style Medium 2' #this is blue
                'style': 'Table Style Medium 2'
            })

            # --- Severity formats: LOW (good) / MEDIUM / HIGH (bad) ---
            low_fmt    = workbook.add_format({'bg_color': '#C6EFCE', 'font_color': '#006100'})  # green
            medium_fmt = workbook.add_format({'bg_color': '#FFEB9C', 'font_color': '#9C5700'})  # amber
            high_fmt   = workbook.add_format({'bg_color': '#FF001E', 'font_color': '#000000'})  # red (same as before)

            def apply_thresholds(col, low, medium, high):
                """low / medium / high are (criteria, value[s]) tuples for conditional_format."""
                for (crit, val), fmt in ((low, low_fmt), (medium, medium_fmt), (high, high_fmt)):
                    rule = {'type': 'cell', 'criteria': crit, 'format': fmt}
                    if crit == 'between':
                        rule['minimum'], rule['maximum'] = val
                    else:
                        rule['value'] = val
                    worksheet.conditional_format(1, col, max_row, col, rule)

            # 1. Mean Other Time (Avg), ms:   LOW <150 | MEDIUM 150-300 | HIGH >300
            apply_thresholds(1,
                             low=('<', 150),
                             medium=('between', (150, 300)),
                             high=('>', 300))

            # 2. Mean Other Time (Peak), ms:  LOW <1000 | MEDIUM 1000-2000 | HIGH >2000
            apply_thresholds(2,
                             low=('<', 1000),
                             medium=('between', (1000, 2000)),
                             high=('>', 2000))

            # 3. Mean Idle Time, %:           LOW >40 | MEDIUM 30-40 | HIGH <30
            apply_thresholds(3,
                             low=('>', 40),
                             medium=('between', (30, 40)),
                             high=('<', 30))

            # 4. Java Work Queue: no new thresholds received, rule unchanged (>= 100 = alert)
            worksheet.conditional_format(1, 4, max_row, 4, {'type': 'cell', 'criteria': '>=', 'value': 100, 'format': high_fmt})

            # Auto-adjust column widths
            for i, col in enumerate(summary_df.columns):
                worksheet.set_column(i, i, len(col) + 5)

            # Legend under the table
            legend_row = max_row + 3
            worksheet.write(legend_row, 0, "Legend")
            worksheet.write(legend_row + 1, 0, "LOW", low_fmt)
            worksheet.write(legend_row + 2, 0, "MEDIUM", medium_fmt)
            worksheet.write(legend_row + 3, 0, "HIGH", high_fmt)
            worksheet.write(legend_row + 1, 1, "Avg <150 ms | Peak <1000 ms | Idle >40 %")
            worksheet.write(legend_row + 2, 1, "Avg 150-300 ms | Peak 1000-2000 ms | Idle 30-40 %")
            worksheet.write(legend_row + 3, 1, "Avg >300 ms | Peak >2000 ms | Idle <30 %")

            writer.close()
            print(f"\n" + "-"*60)
            print(f"SUCCESS: Formatted Excel Table generated at: {full_path}")
            print("-"*60)
        except PermissionError:
            print(f"\n!!! ERROR: Please close '{excel_filename}' before running script. !!!")
        except Exception as e:
            print(f"Error generating Excel: {e}")

if __name__ == "__main__":
    MY_ROOT_PATH = r'C:\Codes\NodeReader_v3\files'
    process_node_data(MY_ROOT_PATH, my_date)
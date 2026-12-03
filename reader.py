import pandas as pd
import os
import re
from date import timestamp as my_date 

# --- Threshold classification (matches the LOW / MEDIUM / HIGH table) ---
# A value is a "breach" when it is MEDIUM or HIGH.
def classify_avg(v):    # Mean Other Time (Avg), ms:  LOW <150 | MEDIUM 150-300 | HIGH >300
    return "High" if v > 300 else ("Medium" if v >= 150 else "Low")

def classify_peak(v):   # Mean Other Time (Peak), ms: LOW <1000 | MEDIUM 1000-2000 | HIGH >2000
    return "High" if v > 2000 else ("Medium" if v >= 1000 else "Low")

def classify_idle(v):   # Mean Idle Time, %:          LOW >40 | MEDIUM 30-40 | HIGH <30
    return "High" if v < 30 else ("Medium" if v <= 40 else "Low")

def classify_java(v):   # Java Work Queue: unchanged rule, >= 100 is an alert
    return "High" if v >= 100 else "Low"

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
    all_breaches = []  # (node, metric, file name, value, severity) for every Medium/High value

    for dirpath, dirnames, filenames in sorted(os.walk(root_path)):
        node_name = os.path.basename(dirpath)
        if not node_name.lower().startswith("node"):
            continue

        csv_files = [f for f in filenames if f.endswith('.csv')]
        perf_results = []
        node_avg_mean = 0.0
        node_max_mean = 0.0
        summary_file_name = None
        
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

            # --- Collect every threshold breach (Medium / High) with its file name ---
            node_breaches = []

            if summary_file_name:
                avg_v = round(node_avg_mean, 2)
                peak_v = round(node_max_mean, 2)
                sev = classify_avg(avg_v)
                if sev != "Low":
                    node_breaches.append((node_name, "Avg Mean Other Time (ms)", summary_file_name, avg_v, sev))
                sev = classify_peak(peak_v)
                if sev != "Low":
                    node_breaches.append((node_name, "Peak Mean Other Time (ms)", summary_file_name, peak_v, sev))

            for _, row in perf_df.iterrows():
                idle_v = round(row["CPU Idle Time (Lowest)"], 2)
                java_v = int(row["JAVA Work Queue (Highest)"])
                sev = classify_idle(idle_v)
                if sev != "Low":
                    node_breaches.append((node_name, "Min CPU Idle Time (%)", row["File Name"], idle_v, sev))
                sev = classify_java(java_v)
                if sev != "Low":
                    node_breaches.append((node_name, "Max Java Work Queue", row["File Name"], java_v, sev))

            print(f"\nThreshold breaches (Medium / High) in {node_name}:")
            if not node_breaches:
                print("  None")
            else:
                for _, metric, fname, val, sev in node_breaches:
                    print(f"  [{sev}] {metric}: {val} - {fname}")
            all_breaches.extend(node_breaches)
            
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

        # --- Consolidated list of all threshold breaches ---
        print(f"\nFiles breaching thresholds (Medium / High) - all nodes -")
        if not all_breaches:
            print("  None")
        else:
            for node, metric, fname, val, sev in all_breaches:
                print(f"  {node: <10} {metric: <28} {fname: <45} {val: <10} {sev}")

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
            bold_fmt   = workbook.add_format({'bold': True})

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

            # --- Files breaching thresholds: table under the summary, same sheet (copy-paste ready for email) ---
            breach_cols = ["Node", "Metric", "File Name", "Value", "Severity"]
            title_row = max_row + 2
            hdr_row = title_row + 1
            n_rows = max(len(all_breaches), 1)
            last_breach_row = hdr_row + n_rows

            worksheet.write(title_row, 0, "Files breaching thresholds (Medium / High)", bold_fmt)
            worksheet.add_table(hdr_row, 0, last_breach_row, len(breach_cols) - 1, {
                'columns': [{'header': c} for c in breach_cols],
                'style': 'Table Style Medium 2'
            })

            if all_breaches:
                for r, (node, metric, fname, val, sev) in enumerate(all_breaches, start=hdr_row + 1):
                    sev_fmt = high_fmt if sev == "High" else medium_fmt
                    worksheet.write(r, 0, node)
                    worksheet.write(r, 1, metric)
                    worksheet.write(r, 2, fname)
                    worksheet.write(r, 3, val, sev_fmt)
                    worksheet.write(r, 4, sev, sev_fmt)
            else:
                for c, text in enumerate(["-", "-", "No thresholds breached", "", ""]):
                    worksheet.write(hdr_row + 1, c, text)

            # Auto-adjust column widths (fits both the summary table and the breach table)
            widths = [len(col) + 5 for col in summary_df.columns]
            for c, h in enumerate(breach_cols):
                widths[c] = max(widths[c], len(h) + 3)
            for node, metric, fname, val, sev in all_breaches:
                for c, text in enumerate([node, metric, fname, val, sev]):
                    widths[c] = max(widths[c], len(str(text)) + 3)
            for i, w in enumerate(widths):
                worksheet.set_column(i, i, w)

            # Legend under the tables
            legend_row = last_breach_row + 3
            worksheet.write(legend_row, 0, "Legend")
            worksheet.write(legend_row + 1, 0, "LOW", low_fmt)
            worksheet.write(legend_row + 2, 0, "MEDIUM", medium_fmt)
            worksheet.write(legend_row + 3, 0, "HIGH", high_fmt)
            worksheet.write(legend_row + 1, 1, "Avg <150 ms | Peak <1000 ms | Idle >40 %")
            worksheet.write(legend_row + 2, 1, "Avg 150-300 ms | Peak 1000-2000 ms | Idle 30-40 %")
            worksheet.write(legend_row + 3, 1, "Avg >300 ms | Peak >2000 ms | Idle <30 % | Java Queue >= 100")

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
#!/usr/bin/env python3
"""fda_reference_benchmark.py - Build FDA ground truth and negative controls.

Creates reference benchmark files for evaluating the pharmacovigilance pipeline
against dated FDA regulatory actions (Drug Safety Communications, Boxed Warnings):
  1. labels/fda_confirmed_pairs.csv: Dated FDA actions with drug_key, pt_key, action_qidx
  2. labels/negative_controls.csv: Known negative control pairs (OMOP benchmark)

Usage:
  python fda_reference_benchmark.py [--db-path FAERSdb/faers.duckdb] [--out-dir labels]
"""
from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

import duckdb
import pandas as pd


# Canonical FDA regulatory actions (Drug Safety Communications & Boxed Warnings)
# Each entry: drug name, adverse event term, action quarter (YYYYQN), reference description
FDA_ACTIONS = [
    # 1. Citalopram & QT prolongation (FDA Drug Safety Comm: Aug 2011)
    ("citalopram", "electrocardiogram qt prolonged", "2011Q3", "FDA DSC: Dose limit due to abnormal heart rhythms (QT prolongation)"),
    ("citalopram", "ventricular tachycardia", "2011Q3", "FDA DSC: Torsades de pointes and ventricular arrhythmia risk"),
    
    # 2. Rosiglitazone (Avandia) & Myocardial infarction (FDA Boxed Warning: Nov 2007)
    ("rosiglitazone", "myocardial infarction", "2007Q4", "FDA Boxed Warning: Increased risk of myocardial ischemic events"),
    
    # 3. Varenicline (Chantix) & Neuropsychiatric/Suicidal ideation (FDA Boxed Warning: Jul 2009)
    ("varenicline", "suicidal ideation", "2009Q3", "FDA Boxed Warning: Serious neuropsychiatric symptoms and suicidality"),
    ("varenicline", "depression", "2009Q3", "FDA Boxed Warning: Depressive mood changes"),
    
    # 4. Celecoxib & Cardiovascular thrombotic events (FDA Boxed Warning: Apr 2005)
    ("celecoxib", "myocardial infarction", "2005Q2", "FDA Boxed Warning: Increased risk of serious cardiovascular thrombotic events"),
    
    # 5. Montelukast (Singulair) & Neuropsychiatric events (FDA Boxed Warning: Mar 2020)
    ("montelukast", "suicidal ideation", "2020Q1", "FDA Boxed Warning: Serious neuropsychiatric events including suicidality"),
    
    # 6. Ketoconazole oral & Hepatotoxicity (FDA Boxed Warning / Withdrawn: Jul 2013)
    ("ketoconazole", "acute hepatic failure", "2013Q3", "FDA DSC: Severe liver injury and adrenal problems"),
    ("ketoconazole", "hepatotoxicity", "2013Q3", "FDA DSC: Liver toxicity restriction"),
    
    # 7. Canagliflozin (Invokana) & Lower limb amputation (FDA Boxed Warning: May 2017)
    ("canagliflozin", "amputation", "2017Q2", "FDA Boxed Warning: Increased risk of leg and foot amputations"),
    
    # 8. Fingolimod (Gilenya) & Progressive multifocal leukoencephalopathy (PML) (FDA DSC: Aug 2015)
    ("fingolimod", "progressive multifocal leukoencephalopathy", "2015Q3", "FDA DSC: Definite PML risk identified"),
    
    # 9. Tramadol & Respiratory depression in children (FDA Contraindication/Warning: Apr 2017)
    ("tramadol", "respiratory depression", "2017Q2", "FDA Restriction: Respiratory depression in ultrarapid CYP2D6 metabolizers"),
    
    # 10. Lorcaserin (Belviq) & Cancer/Malignancy (FDA Safety Communication / Withdrawal: Jan 2020)
    ("lorcaserin", "malignant neoplasm", "2020Q1", "FDA Request for Withdrawal: Potential increased risk of cancer"),
    
    # 11. Dabigatran (Pradaxa) & Gastrointestinal hemorrhage (FDA DSC: Dec 2011)
    ("dabigatran", "gastrointestinal haemorrhage", "2011Q4", "FDA DSC: Evaluating post-market bleeding events"),
    
    # 12. Sitagliptin (Januvia) & Acute pancreatitis (FDA DSC: Sep 2009)
    ("sitagliptin", "pancreatitis acute", "2009Q3", "FDA DSC: Acute pancreatitis including hemorrhagic/necrotizing"),
    
    # 13. Topiramate (Topamax) & Cleft lip/palate (FDA DSC: Mar 2011)
    ("topiramate", "cleft lip", "2011Q1", "FDA DSC: Increased risk of oral clefts in infants exposed in utero"),
    
    # 14. Zolpidem (Ambien) & Impaired next-day alertness (FDA DSC: Jan 2013)
    ("zolpidem", "somnolence", "2013Q1", "FDA DSC: Dose reduction due to next-morning impairment"),
    
    # 15. Hydrochlorothiazide & Non-melanoma skin cancer (FDA Warning: Aug 2020)
    ("hydrochlorothiazide", "squamous cell carcinoma of skin", "2020Q3", "FDA Safety Alert: Small risk of non-melanoma skin cancer"),
    
    # 16. Denosumab (Prolia) & Hypocalcemia / ONJ (FDA Boxed Warning: Sep 2012)
    ("denosumab", "osteonecrosis of jaw", "2012Q3", "FDA Warning: Severe hypocalcemia and osteonecrosis of jaw"),
    
    # 17. Clopidogrel & Diminished efficacy with omeprazole (FDA Boxed Warning: Mar 2010)
    ("clopidogrel", "drug interaction", "2010Q1", "FDA Boxed Warning: Reduced antiplatelet effect with CYP2C19 inhibitors"),
    
    # 18. Sildenafil (Revatio/Viagra) & Sudden vision loss (NAION) (FDA Label Change: Jul 2005)
    ("sildenafil", "ischaemic optic neuropathy", "2005Q3", "FDA Warning: Non-arteritic anterior ischemic optic neuropathy"),
    
    # 19. Spondylitis / Adalimumab & Demyelinating disease (FDA Boxed Warning: Aug 2008)
    ("adalimumab", "demyelination", "2008Q3", "FDA Warning: Central nervous system demyelinating disease"),
    
    # 20. Valproate & Congenital malformations / Autism (FDA Contraindication: May 2013)
    ("valproate", "congenital malformation", "2013Q2", "FDA Contraindication: Decreased IQ and neurodevelopmental disorders"),
]

# Established negative controls (OMOP / literature ground truth: unassociated drug-event pairs)
NEGATIVE_CONTROLS = [
    ("amoxicillin", "alopecia", "OMOP negative control: no known causal association"),
    ("lisinopril", "glaucoma", "OMOP negative control"),
    ("metformin", "tinnitus", "OMOP negative control"),
    ("atorvastatin", "cleft lip", "OMOP negative control"),
    ("ibuprofen", "paraganglioma", "OMOP negative control"),
    ("omeprazole", "pancreatic carcinoma", "OMOP negative control"),
    ("amlodipine", "cataract", "OMOP negative control"),
    ("losartan", "multiple sclerosis", "OMOP negative control"),
    ("simvastatin", "asthma", "OMOP negative control"),
    ("levothyroxine", "melanoma", "OMOP negative control"),
    ("gabapentin", "nephrolithiasis", "OMOP negative control"),
    ("sertraline", "gout", "OMOP negative control"),
    ("metoprolol", "psoriasis", "OMOP negative control"),
    ("pantoprazole", "retinal detachment", "OMOP negative control"),
    ("fluoxetine", "cholecystitis", "OMOP negative control"),
]


def qidx(quarter_id: str) -> int:
    """'2011Q3' -> integer index (year * 4 + quarter - 1)."""
    year = int(quarter_id[:4])
    quarter = int(quarter_id[5])
    return year * 4 + quarter - 1


def build_benchmarks(db_path: str = "FAERSdb/faers.duckdb", out_dir: str = "labels"):
    print("=" * 70)
    print("Building FDA Benchmark Labels & Negative Controls")
    print("=" * 70)

    out_path = Path(out_dir)
    out_path.mkdir(parents=True, exist_ok=True)

    con = duckdb.connect(db_path, read_only=True)

    # 1. Map FDA Actions to real database keys
    confirmed_rows = []
    print("\nMapping FDA Confirmed Actions to database keys...")
    for drug_name, pt_name, q_str, desc in FDA_ACTIONS:
        # Find best drug_key
        d_res = con.execute("""
            SELECT drug_key, drug_name 
            FROM drug_dim 
            WHERE lower(drug_name) = ? OR lower(drug_name) LIKE ?
            ORDER BY CASE WHEN lower(drug_name) = ? THEN 1 ELSE 2 END
            LIMIT 1
        """, [drug_name.lower(), f"%{drug_name.lower()}%", drug_name.lower()]).fetchall()

        if not d_res:
            print(f"  [WARN] Drug not found in drug_dim: {drug_name}")
            continue
        d_key, d_canonical = d_res[0]

        # Find best pt_key
        p_res = con.execute("""
            SELECT pt_key, pt_name 
            FROM pt_dim 
            WHERE lower(pt_name) = ? OR lower(pt_name) LIKE ?
            ORDER BY CASE WHEN lower(pt_name) = ? THEN 1 ELSE 2 END
            LIMIT 1
        """, [pt_name.lower(), f"%{pt_name.lower()}%", pt_name.lower()]).fetchall()

        if not p_res:
            print(f"  [WARN] PT not found in pt_dim: {pt_name}")
            continue
        p_key, p_canonical = p_res[0]

        action_q = qidx(q_str)
        confirmed_rows.append({
            "drug_name": d_canonical,
            "drug_key": str(d_key),
            "pt_name": p_canonical,
            "pt_key": str(p_key),
            "action_quarter": q_str,
            "action_qidx": action_q,
            "regulatory_action": desc,
            "confirmed_flag": 1,
        })
        print(f"  [OK] {d_canonical} ({d_key}) + {p_canonical} ({p_key}) -> Action: {q_str} (qidx={action_q})")

    fda_df = pd.DataFrame(confirmed_rows)
    fda_csv = out_path / "fda_confirmed_pairs.csv"
    fda_df.to_csv(fda_csv, index=False)
    print(f"\nSaved {len(fda_df)} FDA confirmed pairs to: {fda_csv}")

    # 2. Map Negative Controls
    neg_rows = []
    print("\nMapping Negative Controls...")
    for drug_name, pt_name, desc in NEGATIVE_CONTROLS:
        d_res = con.execute("""
            SELECT drug_key, drug_name 
            FROM drug_dim 
            WHERE lower(drug_name) = ? OR lower(drug_name) LIKE ?
            ORDER BY CASE WHEN lower(drug_name) = ? THEN 1 ELSE 2 END
            LIMIT 1
        """, [drug_name.lower(), f"%{drug_name.lower()}%", drug_name.lower()]).fetchall()
        if not d_res:
            continue
        d_key, d_canonical = d_res[0]

        p_res = con.execute("""
            SELECT pt_key, pt_name 
            FROM pt_dim 
            WHERE lower(pt_name) = ? OR lower(pt_name) LIKE ?
            ORDER BY CASE WHEN lower(pt_name) = ? THEN 1 ELSE 2 END
            LIMIT 1
        """, [pt_name.lower(), f"%{pt_name.lower()}%", pt_name.lower()]).fetchall()
        if not p_res:
            continue
        p_key, p_canonical = p_res[0]

        neg_rows.append({
            "drug_name": d_canonical,
            "drug_key": str(d_key),
            "pt_name": p_canonical,
            "pt_key": str(p_key),
            "control_type": "OMOP Negative Control",
            "description": desc,
            "confirmed_flag": 0,
        })

    neg_df = pd.DataFrame(neg_rows)
    neg_csv = out_path / "negative_controls.csv"
    neg_df.to_csv(neg_csv, index=False)
    print(f"Saved {len(neg_df)} Negative Control pairs to: {neg_csv}")

    con.close()


def main(argv=None):
    ap = argparse.ArgumentParser(description="Build FDA ground truth and negative controls")
    ap.add_argument("--db-path", default="FAERSdb/faers.duckdb")
    ap.add_argument("--out-dir", default="labels")
    args = ap.parse_args(argv)

    build_benchmarks(db_path=args.db_path, out_dir=args.out_dir)


if __name__ == "__main__":
    main()
